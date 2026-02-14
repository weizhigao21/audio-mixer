import sys
import os
import re
import glob
import json
import traceback
import subprocess
import tempfile
import shutil
from PyQt5.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QGridLayout, QLineEdit,
    QPushButton, QTextEdit, QFileDialog, QGroupBox, QLabel, QDoubleSpinBox,
    QSlider, QComboBox, QCheckBox, QListWidget, QListWidgetItem, QMessageBox,
    QHBoxLayout, QSplitter, QListView, QTreeView, QSpinBox
)
from PyQt5.QtCore import QThread, pyqtSignal, Qt, QTimer
from pydub import AudioSegment

# 配置文件名
CONFIG_FILE = "mixer_batch_settings.json"

# -----------------------------------------------------------------------------
# 配置管理工具
# -----------------------------------------------------------------------------
class ConfigManager:
    @staticmethod
    def load():
        if not os.path.exists(CONFIG_FILE):
            return {}
        try:
            with open(CONFIG_FILE, 'r', encoding='utf-8') as f:
                return json.load(f)
        except:
            return {}

    @staticmethod
    def save(data):
        try:
            with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
                json.dump(data, f, ensure_ascii=False, indent=4)
        except:
            pass

# -----------------------------------------------------------------------------
# FFmpeg 混音核心类
# -----------------------------------------------------------------------------
class FFmpegMixer:
    @staticmethod
    def check_ffmpeg_available():
        """检查FFmpeg是否可用"""
        try:
            result = subprocess.run(
                ['ffmpeg', '-version'],
                capture_output=True,
                text=True,
                encoding='utf-8',
                errors='ignore',
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0
            )
            return result.returncode == 0
        except:
            return False

    @staticmethod
    def parse_ai_files(folder_path):
        """解析AI文件夹中的文件"""
        ai_files = glob.glob(os.path.join(folder_path, "*.wav"))
        file_data = []
        pattern = r'_(\d{2})-(\d{2})-(\d{2})_'

        for f in ai_files:
            fname = os.path.basename(f)
            match = re.search(pattern, fname)
            if match:
                minute = int(match.group(1))
                second = int(match.group(2))
                ms_part = int(match.group(3))
                total_seconds = minute * 60 + second + (ms_part / 100.0)
                file_data.append({
                    'path': f,
                    'start_sec': total_seconds,
                    'filename': fname,
                    'delay_ms': int(total_seconds * 1000)
                })

        file_data.sort(key=lambda x: x['start_sec'])
        return file_data

    @staticmethod
    def mix_with_ffmpeg(base_path, ai_files_info, output_path, speed_rate=1.0, base_volume_db=0.0, ai_volume_db=0.0, output_format='WAV', log_callback=None):
        """
        使用FFmpeg进行混音
        采用更清晰的处理逻辑，确保原始音频和AI音频的音量处理完全独立
        """
        def log(msg):
            if log_callback:
                log_callback(msg)
        
        # 创建临时目录
        temp_dir = tempfile.mkdtemp(prefix="tts_mixer_")
        
        # 生成日志文件名
        log_file = os.path.join(temp_dir, "ffmpeg_log.txt")
        
        try:
            # 步骤1: 只预处理AI音频文件的速度，不处理音量
            # 音量将在最终混音时统一处理，确保与原始音频独立
            log("🎵 步骤1: 预处理AI音频文件...")
            processed_files = []
            
            for idx, info in enumerate(ai_files_info):
                try:
                    temp_file = os.path.join(temp_dir, f"processed_{idx}.wav")
                    
                    # 构建FFmpeg命令处理单个文件
                    filter_chain = []
                    
                    # 仅处理速度调整，不处理音量
                    if speed_rate != 1.0:
                        # atempo只能处理0.5-2.0的范围
                        if speed_rate >= 0.5 and speed_rate <= 2.0:
                            filter_chain.append(f"atempo={speed_rate:.6f}")
                        else:
                            # 对于超出范围的变速，需要分解
                            atempo_chain = []
                            current_speed = speed_rate
                            while current_speed > 2.0:
                                atempo_chain.append("atempo=2.0")
                                current_speed /= 2.0
                            while current_speed < 0.5:
                                atempo_chain.append("atempo=0.5")
                                current_speed /= 0.5
                            if abs(current_speed - 1.0) > 0.001:
                                atempo_chain.append(f"atempo={current_speed:.6f}")
                            filter_chain.append(','.join(atempo_chain))
                    
                    cmd = [
                        'ffmpeg',
                        '-y',  # 覆盖输出文件
                        '-i', info['path'],
                        '-ar', '44100',  # 设置采样率
                        '-ac', '2',  # 设置为立体声
                    ]
                    
                    if filter_chain:
                        cmd.extend(['-filter:a', ','.join(filter_chain)])
                    
                    cmd.append(temp_file)
                    
                    # 执行命令
                    log(f"  处理: {info['filename']}")
                    
                    process = subprocess.Popen(
                        cmd,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0
                    )
                    
                    stdout, stderr = process.communicate()
                    
                    # 尝试解码输出，忽略错误
                    try:
                        stdout_str = stdout.decode('utf-8', errors='ignore')
                        stderr_str = stderr.decode('utf-8', errors='ignore')
                    except:
                        stdout_str = ""
                        stderr_str = ""
                    
                    if process.returncode != 0 and process.returncode is not None:
                        error_msg = stderr_str[:200] if stderr_str else "未知错误"
                        log(f"  ✗ 处理失败 {info['filename']}: 错误代码 {process.returncode}")
                        if error_msg:
                            log(f"     错误信息: {error_msg}")
                        continue
                    
                    processed_files.append({
                        'path': temp_file,
                        'delay_ms': info['delay_ms']
                    })
                    
                    log(f"  ✓ 已处理: {info['filename']}")
                    
                except Exception as e:
                    log(f"  ✗ 处理异常 {info['filename']}: {str(e)}")
                    continue
            
            if not processed_files:
                raise Exception("没有成功处理的AI音频文件")
            
            # 步骤2: 构建复杂滤波器进行混音，在此处分别处理原始音频和AI音频的音量
            log("🎵 步骤2: 构建混音命令...")
            
            # 构建输入文件列表
            inputs = ['-i', base_path]
            for pf in processed_files:
                inputs.extend(['-i', pf['path']])
            
            # 构建滤波器链
            filter_chains = []
            
            # 1. 处理原始音频 - 完全独立的音量调整
            if base_volume_db != 0.0:
                # 对原始音频应用音量调整
                base_volume_factor = 10 ** (base_volume_db / 20)
                filter_chains.append(f"[0:a]volume={base_volume_factor:.6f}[base_audio]")
                base_input = "base_audio"
            else:
                # 不调整音量，直接使用原始音频
                base_input = "0:a"
            
            # 2. 处理每个AI音频 - 延迟 + 独立音量调整
            delayed_ai_inputs = []
            for i, pf in enumerate(processed_files):
                # 输入索引从1开始（0是背景音频）
                ai_idx = i + 1
                ai_input = f"[{ai_idx}:a]"
                
                # 首先应用音量调整（独立于原始音频）
                if ai_volume_db != 0.0:
                    ai_volume_factor = 10 ** (ai_volume_db / 20)
                    filter_chains.append(f"{ai_input}volume={ai_volume_factor:.6f}[ai_vol{i+1}]")
                    ai_input = f"[ai_vol{i+1}]"
                
                # 然后应用延迟
                delayed_name = f"delayed{i+1}"
                filter_chains.append(f"{ai_input}adelay={pf['delay_ms']}|{pf['delay_ms']}[{delayed_name}]")
                delayed_ai_inputs.append(delayed_name)
            
            # 3. 构建混音部分
            mix_inputs = [base_input]  # 背景音频（可能已调整音量）
            mix_inputs.extend([f"{name}" for name in delayed_ai_inputs])  # 所有延迟后的AI音频
            
            # 混音滤波器：正确的FFmpeg语法应该是[input1][input2]amix=inputs=2[output]
            inputs_str = ''.join([f"[{input_name}]" for input_name in mix_inputs])
            filter_chains.append(f"{inputs_str}amix=inputs={len(mix_inputs)}:duration=longest,volume=1.0[out]")
            
            # 合并所有滤波器
            filter_complex = ';'.join(filter_chains)
            
            # 步骤3: 执行混音
            log("🎵 步骤3: 执行最终混音...")
            
            # 构建最终命令
            cmd = [
                'ffmpeg',
                '-y',
                '-hide_banner',
                '-loglevel', 'error'  # 减少日志输出
            ]
            
            cmd.extend(inputs)
            cmd.extend(['-filter_complex', filter_complex])
            cmd.extend(['-map', '[out]'])
            
            # 设置输出参数
            if output_format.upper() == 'MP3':
                cmd.extend([
                    '-c:a', 'libmp3lame',
                    '-b:a', '320k',
                    '-q:a', '0'
                ])
            else:  # WAV格式
                cmd.extend([
                    '-c:a', 'pcm_s16le',
                    '-ar', '44100',
                    '-ac', '2'
                ])
            
            cmd.append(output_path)
            
            # 显示命令（调试用）
            log(f"  执行混音命令...")
            
            # 执行混音命令
            process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0
            )
            
            stdout, stderr = process.communicate()
            
            # 尝试解码输出
            try:
                stdout_str = stdout.decode('utf-8', errors='ignore')
                stderr_str = stderr.decode('utf-8', errors='ignore')
            except:
                stdout_str = ""
                stderr_str = ""
            
            if process.returncode != 0 and process.returncode is not None:
                error_msg = stderr_str[:300] if stderr_str else "未知错误"
                raise Exception(f"FFmpeg混音失败: {error_msg}")
            
            # 步骤4: 验证输出文件
            if not os.path.exists(output_path):
                raise Exception("输出文件未生成")
            
            file_size = os.path.getsize(output_path) / (1024 * 1024)  # MB
            log(f"✅ 混音完成！输出文件: {output_path} ({file_size:.2f} MB)")
            
            return True
            
        except Exception as e:
            log(f"❌ 处理异常: {str(e)}")
            raise
            
        finally:
            # 清理临时文件
            try:
                shutil.rmtree(temp_dir, ignore_errors=True)
            except:
                pass

# -----------------------------------------------------------------------------
# 核心逻辑线程
# -----------------------------------------------------------------------------
class AudioMixThread(QThread):
    log_signal = pyqtSignal(str)
    finished_signal = pyqtSignal(bool, str, dict)  # success, message, task_info
    progress_signal = pyqtSignal(int)

    def __init__(self, task_info, speed_rate, base_volume_db, ai_volume_db, output_format, use_ffmpeg=True):
        super().__init__()
        self.task_info = task_info
        self.base_path = task_info['base_audio']
        self.ai_folder = task_info['ai_folder']
        self.output_path = task_info['output_path']
        self.speed_rate = speed_rate
        self.base_volume_db = base_volume_db
        self.ai_volume_db = ai_volume_db
        self.output_format = output_format
        self.use_ffmpeg = use_ffmpeg

    def run(self):
        try:
            self.process()
            self.finished_signal.emit(True, self.output_path, self.task_info)
        except Exception as e:
            self.log_signal.emit(f"❌ 错误: {e}\n{traceback.format_exc()}")
            self.finished_signal.emit(False, f"处理失败: {str(e)}", self.task_info)

    def parse_ai_files_according_to_name(self):
        ai_files = glob.glob(os.path.join(self.ai_folder, "*.wav"))
        file_data = []
        pattern = r'_(\d{2})-(\d{2})-(\d{2})_'

        for f in ai_files:
            fname = os.path.basename(f)
            match = re.search(pattern, fname)
            if match:
                minute = int(match.group(1))
                second = int(match.group(2))
                ms_part = int(match.group(3))
                total_seconds = minute * 60 + second + (ms_part / 100.0)
                file_data.append({
                    'path': f, 
                    'start_sec': total_seconds, 
                    'filename': fname,
                    'delay_ms': int(total_seconds * 1000)
                })

        file_data.sort(key=lambda x: x['start_sec'])
        return file_data

    def process(self):
        """主处理函数"""
        base_db_str = f"{self.base_volume_db:+.1f}dB"
        ai_db_str = f"{self.ai_volume_db:+.1f}dB"
        self.log_signal.emit(f"🚀 启动处理 | 加速: {self.speed_rate}x | 原始音量: {base_db_str} | AI音量: {ai_db_str} | 格式: {self.output_format}")
        self.log_signal.emit(f"📋 任务: {os.path.basename(self.base_path)} -> {os.path.basename(self.ai_folder)}")
        
        # 检查输入文件
        if not os.path.exists(self.base_path):
            raise Exception("背景音不存在")
        
        # 解析AI文件
        ai_files_info = self.parse_ai_files_according_to_name()
        if not ai_files_info:
            raise Exception("未找到规范命名的AI文件")
        
        self.log_signal.emit(f"📋 找到 {len(ai_files_info)} 个AI音频片段")
        
        # 检查输入文件是否为视频格式
        video_extensions = ['.mp4', '.avi', '.mov', '.mkv', '.wmv']
        input_ext = os.path.splitext(self.base_path)[1].lower()
        is_video = input_ext in video_extensions
        
        if is_video:
            self.log_signal.emit(f"🎬 检测到视频文件: {input_ext}，将使用FFmpeg处理")
            # 对于视频文件，强制使用FFmpeg处理
            self.use_ffmpeg = True
        
        # 检查FFmpeg是否可用
        if self.use_ffmpeg:
            self.log_signal.emit("⚡ 使用FFmpeg加速处理...")
            if not FFmpegMixer.check_ffmpeg_available():
                if is_video:
                    raise Exception("FFmpeg不可用，无法处理视频文件")
                else:
                    self.log_signal.emit("⚠️ FFmpeg不可用，将使用Python处理")
                    self.use_ffmpeg = False
        
        # 使用FFmpeg处理
        if self.use_ffmpeg:
            try:
                success = FFmpegMixer.mix_with_ffmpeg(
                    base_path=self.base_path,
                    ai_files_info=ai_files_info,
                    output_path=self.output_path,
                    speed_rate=self.speed_rate,
                    base_volume_db=self.base_volume_db,
                    ai_volume_db=self.ai_volume_db,
                    output_format=self.output_format,
                    log_callback=self.log_signal.emit
                )
                
                if not success:
                    raise Exception("FFmpeg处理失败")
                    
            except Exception as e:
                self.log_signal.emit(f"⚠️ FFmpeg处理失败: {e}")
                self.log_signal.emit("🔄 回退到Python处理...")
                self.process_with_pydub()
        else:
            self.process_with_pydub()
    
    def process_with_pydub(self):
        """使用pydub处理（备选方案）"""
        self.log_signal.emit("🐍 使用Python处理（较慢）...")
        
        from pydub.effects import speedup
        
        # 读取背景音频
        base_audio = AudioSegment.from_file(self.base_path)
        
        # 应用原始音频音量调整
        if self.base_volume_db != 0.0:
            base_audio = base_audio.apply_gain(self.base_volume_db)
        
        current_mix = base_audio
        
        ai_files_info = self.parse_ai_files_according_to_name()
        
        # 处理每个AI片段
        for idx, info in enumerate(ai_files_info):
            target_ms = info['start_sec'] * 1000
            self.log_signal.emit(f"[{idx+1}/{len(ai_files_info)}] {info['start_sec']:.2f}s -> {info['filename']}")
            
            try:
                # 读取AI音频
                raw_seg = AudioSegment.from_file(info['path'])
                
                # 音量调整
                if self.ai_volume_db != 0.0:
                    raw_seg = raw_seg.apply_gain(self.ai_volume_db)
                
                # 速度调整
                if self.speed_rate > 1.0:
                    try:
                        raw_seg = speedup(raw_seg, playback_speed=self.speed_rate)
                    except:
                        raw_seg = raw_seg.speedup(playback_speed=self.speed_rate)
                
                # 确保背景音频足够长
                if len(current_mix) < target_ms:
                    gap = target_ms - len(current_mix)
                    current_mix = current_mix + AudioSegment.silent(duration=gap)
                
                # 叠加音频
                current_mix = current_mix.overlay(raw_seg, position=target_ms)
                
            except Exception as e:
                self.log_signal.emit(f"⚠️ 处理失败 {info['filename']}: {e}")
        
        # 创建输出目录
        out_dir = os.path.dirname(self.output_path)
        if out_dir and not os.path.exists(out_dir):
            os.makedirs(out_dir, exist_ok=True)
        
        # 标准化音频
        current_mix = current_mix.normalize(headroom=1.0)
        
        # 导出
        export_format = self.output_format.lower()
        if export_format == 'mp3':
            current_mix.export(self.output_path, format=export_format, bitrate="320k")
        else:
            current_mix.export(self.output_path, format=export_format)
        
        self.log_signal.emit(f"✅ Python处理完成: {self.output_path}")

# -----------------------------------------------------------------------------
# 批量任务管理器
# -----------------------------------------------------------------------------
class BatchTaskManager:
    def __init__(self):
        self.tasks = []
        self.is_running = False
        self.completed_tasks = 0
        self.failed_tasks = 0
        self.running_threads = 0
        self.max_concurrent_threads = 2  # 默认最大并发线程数
        
        # 任务状态跟踪
        self.task_status = {}
    
    def set_max_threads(self, max_threads):
        """设置最大并发线程数"""
        self.max_concurrent_threads = max(1, max_threads)
    
    def clear_tasks(self):
        self.tasks = []
        self.is_running = False
        self.completed_tasks = 0
        self.failed_tasks = 0
        self.running_threads = 0
        self.task_status = {}
    
    def add_task(self, base_audio, ai_folder, output_path):
        """添加单个任务"""
        task = {
            'base_audio': base_audio,
            'ai_folder': ai_folder,
            'output_path': output_path,
            'status': 'pending'  # pending, running, completed, failed
        }
        task_id = len(self.tasks)
        self.tasks.append(task)
        self.task_status[task_id] = task
        return task
    
    def generate_tasks(self, base_audios, ai_folders, output_format, output_dir=None):
        """根据原始音频和AI文件夹生成任务列表"""
        self.clear_tasks()
        
        def normalize_string(s):
            """标准化字符串，去除不可见字符和空白字符"""
            if not s:
                return s
            # 去除前后空白字符（包括换行符、制表符等）
            s = s.strip()
            # 替换连续的空白字符为单个空格
            s = ' '.join(s.split())
            return s
        
        # 提取原始音频的基本名称（不含扩展名）
        base_audio_names = {}
        for audio_path in base_audios:
            base_name = os.path.splitext(os.path.basename(audio_path))[0]
            normalized_name = normalize_string(base_name)
            base_audio_names[normalized_name] = audio_path
        
        # 提取AI文件夹的名称（注意：文件夹名中的点号不是扩展名分隔符，不要使用splitext）
        ai_folder_names = {}
        for folder_path in ai_folders:
            folder_name = os.path.basename(folder_path)
            # 直接使用文件夹名，不进行splitext处理（文件夹名中的点号不是扩展名）
            normalized_folder_name = normalize_string(folder_name)
            ai_folder_names[normalized_folder_name] = folder_path
        
        # 调试信息：打印实际用于匹配的音频和文件夹名称
        debug_info = []
        debug_info.append(f"\n🔧 调试信息：")
        debug_info.append(f"   音频名称（标准化后用于匹配）:")
        for name in base_audio_names:
            debug_info.append(f"   - '{name}' (长度: {len(name)}, 类型: {type(name).__name__})")
        
        debug_info.append(f"   文件夹名称（标准化后用于匹配）:")
        for name in ai_folder_names:
            debug_info.append(f"   - '{name}' (长度: {len(name)}, 类型: {type(name).__name__})")
        
        # 匹配任务：原始音频名称与文件夹名称相同
        matched_tasks = []
        
        # 遍历所有原始音频，查找匹配的AI文件夹
        for name, audio_path in base_audio_names.items():
            debug_info.append(f"   检查音频 '{name}' 是否在文件夹列表中...")
            if name in ai_folder_names:
                debug_info.append(f"   ✓ 匹配成功！")
                folder_path = ai_folder_names[name]
                # 生成输出路径
                if output_dir:
                    output_path = os.path.join(output_dir, f"{name}_双语.{output_format.lower()}")
                else:
                    # 默认输出到原始音频所在目录的"双语"子目录
                    base_dir = os.path.dirname(audio_path)
                    bilingual_dir = os.path.join(base_dir, "双语")
                    os.makedirs(bilingual_dir, exist_ok=True)
                    output_path = os.path.join(bilingual_dir, f"{name}_双语.{output_format.lower()}")
                
                task = self.add_task(audio_path, folder_path, output_path)
                matched_tasks.append(task)
            else:
                debug_info.append(f"   ✗ 匹配失败！")
                # 尝试找出可能的匹配项，显示相似度
                for folder_name in ai_folder_names:
                    # 计算简单的相似度：相同字符的数量
                    same_chars = sum(1 for a, b in zip(name, folder_name) if a == b)
                    similarity = same_chars / max(len(name), len(folder_name)) * 100
                    if similarity > 80:  # 相似度超过80%的显示
                        debug_info.append(f"     可能的匹配: '{folder_name}' (相似度: {similarity:.1f}%)")
        
        # 将调试信息存储到任务管理器中，以便在前端显示
        self.debug_info = "\n".join(debug_info)
        
        return matched_tasks
    
    def get_pending_tasks(self):
        """获取所有待处理任务"""
        pending = []
        for task_id, task in self.task_status.items():
            if task['status'] == 'pending':
                pending.append((task_id, task))
        return pending
    
    def start_task(self, task_id):
        """标记任务为运行中"""
        if task_id in self.task_status:
            self.task_status[task_id]['status'] = 'running'
            self.running_threads += 1
    
    def complete_task(self, task_id):
        """标记任务为已完成"""
        if task_id in self.task_status:
            self.task_status[task_id]['status'] = 'completed'
            self.running_threads -= 1
            self.completed_tasks += 1
    
    def fail_task(self, task_id):
        """标记任务为失败"""
        if task_id in self.task_status:
            self.task_status[task_id]['status'] = 'failed'
            self.running_threads -= 1
            self.failed_tasks += 1
    
    def is_all_tasks_completed(self):
        """检查是否所有任务都已完成"""
        total = len(self.tasks)
        return self.completed_tasks + self.failed_tasks == total
    
    def can_start_new_thread(self):
        """检查是否可以启动新线程"""
        return self.running_threads < self.max_concurrent_threads
    
    def get_task_status_summary(self):
        """获取任务状态摘要"""
        total = len(self.tasks)
        pending = len([t for t in self.task_status.values() if t['status'] == 'pending'])
        running = self.running_threads
        completed = self.completed_tasks
        failed = self.failed_tasks
        
        return {
            'total': total,
            'pending': pending,
            'running': running,
            'completed': completed,
            'failed': failed
        }

# -----------------------------------------------------------------------------
# 主界面类
# -----------------------------------------------------------------------------
class BatchMixApp(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("TTS批量混音助手 (FFmpeg加速版)")
        self.setMinimumSize(900, 700)
        self.resize(1000, 800)
        
        self.config = ConfigManager.load()
        self.last_browse_dir = os.getcwd()
        
        # 任务管理器
        self.task_manager = BatchTaskManager()
        self.running_threads = {}  # 存储当前运行的线程，key为task_id，value为线程对象
        self.max_thread_spin = None  # 最大并发线程数控件
        
        # UI组件
        self.init_ui()
        self.setup_drag_drop()
        self.update_sys_info()
    
    def setup_drag_drop(self):
        """设置拖放功能"""
        # 启用拖放
        self.setAcceptDrops(True)
        self.base_audio_list.setAcceptDrops(True)
        self.ai_folder_list.setAcceptDrops(True)
        
        # 设置拖放模式
        self.base_audio_list.setDragDropMode(self.base_audio_list.DragDrop)
        self.ai_folder_list.setDragDropMode(self.ai_folder_list.DragDrop)
        
        # 允许从外部拖动文件到列表
        self.base_audio_list.setDefaultDropAction(Qt.CopyAction)
        self.ai_folder_list.setDefaultDropAction(Qt.CopyAction)
    
    def init_ui(self):
        main_widget = QWidget()
        self.setCentralWidget(main_widget)
        layout = QVBoxLayout(main_widget)
        layout.setSpacing(10)
        
        # 创建分割器
        splitter = QSplitter(Qt.Vertical)
        
        # 上半部分：控制面板
        control_panel = QWidget()
        control_layout = QVBoxLayout(control_panel)
        
        # 1. 多选路径设置
        grid = QGridLayout()
        grid.setSpacing(5)
        
        # 原始音视频列表
        grid.addWidget(QLabel("原始音视频列表:"), 0, 0)
        
        # 原始音频列表和按钮
        audio_list_layout = QVBoxLayout()
        self.base_audio_list = QListWidget()
        self.base_audio_list.setSelectionMode(QListWidget.ExtendedSelection)
        # 为音频列表添加拖放事件处理
        self.base_audio_list.dragEnterEvent = self.list_drag_enter_event
        self.base_audio_list.dragMoveEvent = self.list_drag_move_event
        self.base_audio_list.dropEvent = lambda event: self.list_drop_event(event, is_audio=True)
        audio_list_layout.addWidget(self.base_audio_list)
        
        audio_btn_layout = QHBoxLayout()
        btn_add_audio = QPushButton("添加音频")
        btn_add_audio.clicked.connect(self.add_base_audios)
        btn_remove_audio = QPushButton("移除所选")
        btn_remove_audio.clicked.connect(self.remove_selected_audios)
        btn_clear_audio = QPushButton("清空")
        btn_clear_audio.clicked.connect(self.clear_base_audios)
        
        audio_btn_layout.addWidget(btn_add_audio)
        audio_btn_layout.addWidget(btn_remove_audio)
        audio_btn_layout.addWidget(btn_clear_audio)
        audio_list_layout.addLayout(audio_btn_layout)
        
        grid.addLayout(audio_list_layout, 0, 1, 1, 3)
        
        # AI文件夹列表
        grid.addWidget(QLabel("AI文件夹列表:"), 1, 0)
        
        # AI文件夹列表和按钮
        folder_list_layout = QVBoxLayout()
        self.ai_folder_list = QListWidget()
        self.ai_folder_list.setSelectionMode(QListWidget.ExtendedSelection)
        # 为文件夹列表添加拖放事件处理
        self.ai_folder_list.dragEnterEvent = self.list_drag_enter_event
        self.ai_folder_list.dragMoveEvent = self.list_drag_move_event
        self.ai_folder_list.dropEvent = lambda event: self.list_drop_event(event, is_audio=False)
        folder_list_layout.addWidget(self.ai_folder_list)
        
        folder_btn_layout = QHBoxLayout()
        btn_add_folder = QPushButton("添加文件夹")
        btn_add_folder.clicked.connect(self.add_ai_folders)
        btn_remove_folder = QPushButton("移除所选")
        btn_remove_folder.clicked.connect(self.remove_selected_folders)
        btn_clear_folder = QPushButton("清空")
        btn_clear_folder.clicked.connect(self.clear_ai_folders)
        
        folder_btn_layout.addWidget(btn_add_folder)
        folder_btn_layout.addWidget(btn_remove_folder)
        folder_btn_layout.addWidget(btn_clear_folder)
        folder_list_layout.addLayout(folder_btn_layout)
        
        grid.addLayout(folder_list_layout, 1, 1, 1, 3)
        
        grid.setColumnStretch(1, 1)
        
        group = QGroupBox("1. 批量路径设置")
        group.setLayout(grid)
        control_layout.addWidget(group)
        
        # 2. 参数调节
        grid_param = QGridLayout()
        grid_param.setSpacing(5)
        
        # 速度调节
        self.speed_spin = QDoubleSpinBox()
        self.speed_spin.setRange(0.5, 3.0)
        self.speed_spin.setSingleStep(0.05)
        self.speed_spin.setValue(self.config.get('speed', 1.05))
        self.speed_spin.setSuffix("x")
        self.speed_spin.valueChanged.connect(self.save_config)
        grid_param.addWidget(QLabel("速度:"), 0, 0)
        grid_param.addWidget(self.speed_spin, 0, 1)

        # 原始音频音量调节
        self.base_vol_input = QDoubleSpinBox()
        self.base_vol_input.setRange(-30.0, 30.0)
        self.base_vol_input.setSingleStep(0.5)
        self.base_vol_input.setDecimals(1)
        self.base_vol_input.setSuffix(" dB")
        
        saved_base_vol = self.config.get('base_volume_db')
        if saved_base_vol is None:
            self.base_vol_input.setValue(0.0)  # 默认不调整原始音频音量
        else:
            clamped_val = max(-30.0, min(30.0, saved_base_vol))
            self.base_vol_input.setValue(clamped_val)
            
        self.base_vol_input.valueChanged.connect(self.save_config)
        
        self.base_vol_slider = QSlider(Qt.Horizontal)
        self.base_vol_slider.setRange(-300, 300)
        self.base_vol_input.valueChanged.connect(self.update_base_slider_from_spin)
        self.base_vol_slider.valueChanged.connect(self.update_base_spin_from_slider)
        self.update_base_slider_from_spin(self.base_vol_input.value())

        grid_param.addWidget(QLabel("原始音频音量:"), 1, 0)
        grid_param.addWidget(self.base_vol_input, 1, 1)
        grid_param.addWidget(self.base_vol_slider, 1, 2, 1, 2)

        # AI音频音量调节
        self.ai_vol_input = QDoubleSpinBox()
        self.ai_vol_input.setRange(-30.0, 30.0)
        self.ai_vol_input.setSingleStep(0.5)
        self.ai_vol_input.setDecimals(1)
        self.ai_vol_input.setSuffix(" dB")
        
        saved_ai_vol = self.config.get('ai_volume_db')
        if saved_ai_vol is None:
            self.ai_vol_input.setValue(0.0)
        else:
            clamped_val = max(-30.0, min(30.0, saved_ai_vol))
            self.ai_vol_input.setValue(clamped_val)
            
        self.ai_vol_input.valueChanged.connect(self.save_config)
        
        self.ai_vol_slider = QSlider(Qt.Horizontal)
        self.ai_vol_slider.setRange(-300, 300)
        self.ai_vol_input.valueChanged.connect(self.update_ai_slider_from_spin)
        self.ai_vol_slider.valueChanged.connect(self.update_ai_spin_from_slider)
        self.update_ai_slider_from_spin(self.ai_vol_input.value())

        grid_param.addWidget(QLabel("AI音频音量:"), 2, 0)
        grid_param.addWidget(self.ai_vol_input, 2, 1)
        grid_param.addWidget(self.ai_vol_slider, 2, 2, 1, 2)
        
        # 输出格式
        self.format_combo = QComboBox()
        self.format_combo.addItems(["WAV", "MP3"])
        saved_format = self.config.get('format', 'WAV')
        index = self.format_combo.findText(saved_format)
        if index >= 0:
            self.format_combo.setCurrentIndex(index)
        self.format_combo.currentTextChanged.connect(self.save_config)
        
        grid_param.addWidget(QLabel("输出格式:"), 0, 2)
        grid_param.addWidget(self.format_combo, 0, 3)
        
        # 输出目录选择
        grid_param.addWidget(QLabel("输出目录:"), 3, 0)
        
        output_dir_layout = QHBoxLayout()
        self.output_dir_edit = QLineEdit(self.config.get('output_dir', ''))
        self.output_dir_edit.setPlaceholderText("留空则使用默认路径")
        output_dir_layout.addWidget(self.output_dir_edit)
        
        btn_pick_output = QPushButton("浏览")
        btn_pick_output.clicked.connect(self.pick_output_dir)
        output_dir_layout.addWidget(btn_pick_output)
        
        grid_param.addLayout(output_dir_layout, 3, 1, 1, 3)
        
        # 并发线程数设置
        grid_param.addWidget(QLabel("最大并发线程:"), 4, 0)
        self.max_thread_spin = QSpinBox()
        self.max_thread_spin.setRange(1, 8)
        self.max_thread_spin.setValue(self.config.get('max_threads', 2))
        self.max_thread_spin.setSuffix(" 线程")
        self.max_thread_spin.valueChanged.connect(self.save_config)
        grid_param.addWidget(self.max_thread_spin, 4, 1)
        
        # FFmpeg加速选项
        self.ffmpeg_check = QCheckBox("使用FFmpeg加速 (推荐) 注：音量会出现问题")
        self.ffmpeg_check.setChecked(self.config.get('use_ffmpeg', True))
        self.ffmpeg_check.stateChanged.connect(self.save_config)
        grid_param.addWidget(self.ffmpeg_check, 5, 0, 1, 4)
        
        grid_param.setColumnStretch(2, 1)
        
        group_param = QGroupBox("2. 参数调节")
        group_param.setLayout(grid_param)
        control_layout.addWidget(group_param)
        
        # 3. 系统信息
        self.sys_info = QLabel()
        self.sys_info.setStyleSheet("color: #666; font-size: 9pt; background-color: #f8f8f8; padding: 5px; border-radius: 3px;")
        self.sys_info.setWordWrap(True)
        self.sys_info.setMaximumHeight(40)
        control_layout.addWidget(self.sys_info)
        
        # 4. 任务信息
        self.task_info = QLabel()
        self.task_info.setStyleSheet("color: #555; font-size: 9pt; background-color: #f0f0f0; padding: 5px; border-radius: 3px;")
        self.task_info.setWordWrap(True)
        self.task_info.setMaximumHeight(40)
        self.update_task_info()
        control_layout.addWidget(self.task_info)
        
        # 5. 运行控制按钮
        btn_layout = QHBoxLayout()
        
        self.btn_generate = QPushButton("生成任务列表")
        self.btn_generate.clicked.connect(self.generate_tasks)
        btn_layout.addWidget(self.btn_generate)
        
        self.btn_run = QPushButton("开始批量处理")
        self.btn_run.setStyleSheet("""
            QPushButton {
                background-color: #4CAF50; 
                color: white; 
                font-size: 16px; 
                padding: 10px; 
                font-weight: bold;
                border-radius: 5px;
            }
            QPushButton:hover {
                background-color: #45a049;
            }
            QPushButton:disabled {
                background-color: #cccccc;
                color: #666666;
            }
        """)
        self.btn_run.clicked.connect(self.start_batch_process)
        btn_layout.addWidget(self.btn_run)
        
        self.btn_stop = QPushButton("停止处理")
        self.btn_stop.setStyleSheet("""
            QPushButton {
                background-color: #f44336; 
                color: white; 
                font-size: 16px; 
                padding: 10px; 
                font-weight: bold;
                border-radius: 5px;
            }
            QPushButton:hover {
                background-color: #da190b;
            }
            QPushButton:disabled {
                background-color: #cccccc;
                color: #666666;
            }
        """)
        self.btn_stop.clicked.connect(self.stop_batch_process)
        self.btn_stop.setEnabled(False)
        btn_layout.addWidget(self.btn_stop)
        
        self.btn_clear = QPushButton("清空所有")
        self.btn_clear.clicked.connect(self.clear_all)
        btn_layout.addWidget(self.btn_clear)
        
        control_layout.addLayout(btn_layout)
        
        # 将控制面板添加到分割器
        splitter.addWidget(control_panel)
        
        # 下半部分：日志区域
        log_widget = QWidget()
        log_layout = QVBoxLayout(log_widget)
        
        log_layout.addWidget(QLabel("处理日志:"))
        self.log_area = QTextEdit()
        self.log_area.setReadOnly(True)
        self.log_area.setStyleSheet("""
            QTextEdit {
                font-family: 'Consolas', 'Monaco', monospace; 
                font-size: 9pt; 
                background-color: #1e1e1e; 
                color: #00ff00;
                border: 1px solid #444;
                border-radius: 3px;
            }
        """)
        log_layout.addWidget(self.log_area)
        
        # 将日志区域添加到分割器
        splitter.addWidget(log_widget)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 2)
        
        layout.addWidget(splitter)
        
    def update_sys_info(self):
        """更新系统信息"""
        ffmpeg_status = "✅ FFmpeg可用" if FFmpegMixer.check_ffmpeg_available() else "⚠️ FFmpeg未安装"
        self.sys_info.setText(f"系统状态: {ffmpeg_status} | 使用FFmpeg可大幅提升处理速度")
    
    def update_task_info(self):
        """更新任务信息"""
        audio_count = self.base_audio_list.count()
        folder_count = self.ai_folder_list.count()
        task_count = len(self.task_manager.tasks)
        
        info = f"📋 原始音频: {audio_count}个 | AI文件夹: {folder_count}个 | 待处理任务: {task_count}个"
        if self.task_manager.is_running:
            # 使用现有的属性来显示处理状态
            completed = self.task_manager.completed_tasks
            failed = self.task_manager.failed_tasks
            running = self.task_manager.running_threads
            processed = completed + failed
            total = len(self.task_manager.tasks)
            info += f" | 状态: 处理中 ({processed}/{total}) | 运行线程: {running}个"
        else:
            info += " | 状态: 就绪"
        
        self.task_info.setText(info)
    
    def add_base_audios(self):
        """添加多个原始音频"""
        start_dir = self.last_browse_dir
        if self.base_audio_list.count() > 0:
            first_item = self.base_audio_list.item(0)
            start_dir = os.path.dirname(first_item.text())
        
        paths, _ = QFileDialog.getOpenFileNames(
            self, 
            "选择原始音频/视频", 
            directory=start_dir, 
            filter="音视频文件 (*.wav *.mp3 *.flac *.m4a *.mp4 *.avi *.mov *.mkv *.wmv)"
        )
        
        if paths:
            for path in paths:
                # 检查是否已存在
                exists = False
                for i in range(self.base_audio_list.count()):
                    if self.base_audio_list.item(i).text() == path:
                        exists = True
                        break
                if not exists:
                    item = QListWidgetItem(path)
                    self.base_audio_list.addItem(item)
            
            if paths:
                self.last_browse_dir = os.path.dirname(paths[0])
                self.save_config()
                self.update_task_info()
    
    def remove_selected_audios(self):
        """移除所选原始音频"""
        for item in self.base_audio_list.selectedItems():
            self.base_audio_list.takeItem(self.base_audio_list.row(item))
        self.save_config()
        self.update_task_info()
    
    def clear_base_audios(self):
        """清空原始音频列表"""
        self.base_audio_list.clear()
        self.save_config()
        self.update_task_info()
    
    def add_ai_folders(self):
        """添加多个AI文件夹"""
        start_dir = self.last_browse_dir
        if self.ai_folder_list.count() > 0:
            first_item = self.ai_folder_list.item(0)
            start_dir = first_item.text()
        
        # 使用自定义方式实现多选文件夹
        from PyQt5.QtWidgets import QFileDialog
        
        # 创建文件对话框
        dialog = QFileDialog(self, "选择AI音频文件夹")
        dialog.setFileMode(QFileDialog.DirectoryOnly)
        dialog.setOption(QFileDialog.DontUseNativeDialog, True)
        
        # 获取对话框的所有列表视图和树视图
        # 设置列表视图的选择模式
        for view in dialog.findChildren(QListView):
            view.setSelectionMode(QListView.ExtendedSelection)
        
        # 设置树视图的选择模式
        for view in dialog.findChildren(QTreeView):
            view.setSelectionMode(QTreeView.ExtendedSelection)
        
        # 执行对话框
        if dialog.exec_() == QFileDialog.Accepted:
            selected_paths = dialog.selectedFiles()
            
            if selected_paths:
                # 添加所有选择的文件夹
                added_count = 0
                for path in selected_paths:
                    # 检查是否已存在
                    exists = False
                    for i in range(self.ai_folder_list.count()):
                        if self.ai_folder_list.item(i).text() == path:
                            exists = True
                            break
                    if not exists:
                        item = QListWidgetItem(path)
                        self.ai_folder_list.addItem(item)
                        added_count += 1
                
                if selected_paths:
                    self.last_browse_dir = os.path.dirname(selected_paths[0])
                
                self.log(f"📁 添加了 {added_count} 个AI文件夹")
                self.save_config()
                self.update_task_info()
    
    def remove_selected_folders(self):
        """移除所选AI文件夹"""
        for item in self.ai_folder_list.selectedItems():
            self.ai_folder_list.takeItem(self.ai_folder_list.row(item))
        self.save_config()
        self.update_task_info()
    
    def clear_ai_folders(self):
        """清空AI文件夹列表"""
        self.ai_folder_list.clear()
        self.save_config()
        self.update_task_info()
    
    def pick_output_dir(self):
        """选择输出目录"""
        start_dir = self.last_browse_dir
        if self.output_dir_edit.text() and os.path.exists(self.output_dir_edit.text()):
            start_dir = self.output_dir_edit.text()
        
        path = QFileDialog.getExistingDirectory(self, "选择输出目录", directory=start_dir)
        if path:
            self.output_dir_edit.setText(path)
            self.last_browse_dir = path
            self.save_config()
    
    def generate_tasks(self):
        """生成任务列表"""
        # 获取原始音频列表
        base_audios = []
        for i in range(self.base_audio_list.count()):
            base_audios.append(self.base_audio_list.item(i).text())
        
        # 获取AI文件夹列表
        ai_folders = []
        for i in range(self.ai_folder_list.count()):
            ai_folders.append(self.ai_folder_list.item(i).text())
        
        if not base_audios:
            QMessageBox.warning(self, "警告", "请先添加原始音频文件")
            return
        
        if not ai_folders:
            QMessageBox.warning(self, "警告", "请先添加AI文件夹")
            return
        
        # 获取输出格式
        output_format = self.format_combo.currentText()
        
        # 获取输出目录
        output_dir = self.output_dir_edit.text().strip() if self.output_dir_edit.text().strip() else None
        
        # 生成任务
        matched_tasks = self.task_manager.generate_tasks(base_audios, ai_folders, output_format, output_dir)
        
        # 显示详细的匹配信息
        self.log(f"🎯 开始生成任务")
        self.log(f"📋 原始音频: {len(base_audios)}个 | AI文件夹: {len(ai_folders)}个")
        
        # 提取音频和文件夹名称用于调试
        base_names = [os.path.splitext(os.path.basename(audio))[0] for audio in base_audios]
        folder_names = [os.path.basename(folder) for folder in ai_folders]
        
        self.log(f"\n🔍 音频名称列表:")
        for name in base_names:
            self.log(f"   - {name}")
        
        self.log(f"\n📁 文件夹名称列表:")
        for name in folder_names:
            self.log(f"   - {name}")
        
        # 显示后端生成的调试信息
        if hasattr(self.task_manager, 'debug_info'):
            self.log(self.task_manager.debug_info)
        
        if not matched_tasks:
            self.log(f"\n❌ 未找到匹配的音频和文件夹对！")
            self.log(f"\n💡 请检查:")
            self.log(f"   1. 音频文件名（不含扩展名）是否与文件夹名完全匹配")
            self.log(f"   2. 确保音频文件和对应的AI文件夹都已添加")
            self.log(f"   3. 匹配不区分顺序，只基于名称匹配")
            QMessageBox.warning(self, "警告", "未找到匹配的音频和文件夹对，请检查文件名是否对应")
            return
        
        # 显示匹配结果
        self.log(f"\n✅ 生成任务完成")
        self.log(f"📋 匹配到 {len(matched_tasks)} 个任务")
        for task in matched_tasks:
            base_name = os.path.basename(task['base_audio'])
            folder_name = os.path.basename(task['ai_folder'])
            output_name = os.path.basename(task['output_path'])
            self.log(f"   ✓ {base_name} -> {folder_name} -> {output_name}")
        
        self.update_task_info()
        QMessageBox.information(self, "信息", f"成功生成 {len(matched_tasks)} 个任务")
    
    def start_batch_process(self):
        """开始批量处理"""
        if len(self.task_manager.tasks) == 0:
            QMessageBox.warning(self, "警告", "请先生成任务列表")
            return
        
        if self.task_manager.is_running:
            QMessageBox.warning(self, "警告", "处理已在进行中")
            return
        
        # 检查FFmpeg
        use_ffmpeg = self.ffmpeg_check.isChecked()
        if use_ffmpeg and not FFmpegMixer.check_ffmpeg_available():
            reply = QMessageBox.question(
                self, "提示", "FFmpeg未安装，是否继续使用Python处理？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No
            )
            if reply == QMessageBox.No:
                return
            use_ffmpeg = False
        
        # 设置最大并发线程数
        self.task_manager.set_max_threads(self.max_thread_spin.value())
        
        # 开始处理
        self.task_manager.is_running = True
        self.btn_run.setEnabled(False)
        self.btn_stop.setEnabled(True)
        self.btn_generate.setEnabled(False)
        self.btn_clear.setEnabled(False)
        self.running_threads.clear()  # 清空运行线程字典
        
        self.log("🚀 开始批量处理")
        self.log(f"⚙️  最大并发线程数: {self.task_manager.max_concurrent_threads}")
        
        # 开始分配任务
        self.assign_tasks()
        self.update_task_info()
    
    def assign_tasks(self):
        """分配任务到线程"""
        # 获取所有待处理任务
        pending_tasks = self.task_manager.get_pending_tasks()
        
        # 逐个分配任务，直到达到最大并发数
        for task_id, task in pending_tasks:
            if self.task_manager.can_start_new_thread():
                # 启动任务
                self.start_task(task_id, task)
            else:
                break
    
    def start_task(self, task_id, task):
        """启动单个任务的处理线程"""
        self.log(f"\n" + "=" * 60)
        self.log(f"📌 开始处理任务 {task_id + 1}/{len(self.task_manager.tasks)}")
        self.log(f"   原始音频: {os.path.basename(task['base_audio'])}")
        self.log(f"   AI文件夹: {os.path.basename(task['ai_folder'])}")
        self.log(f"   输出文件: {os.path.basename(task['output_path'])}")
        self.log("=" * 60)
        
        # 标记任务为运行中
        self.task_manager.start_task(task_id)
        
        # 启动处理线程
        thread = AudioMixThread(
            task_info=task,
            speed_rate=self.speed_spin.value(),
            base_volume_db=self.base_vol_input.value(),
            ai_volume_db=self.ai_vol_input.value(),
            output_format=self.format_combo.currentText(),
            use_ffmpeg=self.ffmpeg_check.isChecked()
        )
        
        # 连接信号
        thread.log_signal.connect(self.log)
        thread.finished_signal.connect(lambda success, msg, info, tid=task_id: self.on_task_finished(success, msg, info, tid))
        
        # 存储线程
        self.running_threads[task_id] = thread
        
        # 启动线程
        thread.start()
        self.update_task_info()
    
    def on_task_finished(self, success, message, task_info, task_id):
        """单个任务完成回调"""
        if success:
            self.log(f"✅ 任务 {task_id + 1}/{len(self.task_manager.tasks)} 完成")
            self.task_manager.complete_task(task_id)
        else:
            self.log(f"❌ 任务 {task_id + 1}/{len(self.task_manager.tasks)} 失败: {message}")
            self.task_manager.fail_task(task_id)
        
        # 从运行线程字典中移除
        if task_id in self.running_threads:
            del self.running_threads[task_id]
        
        # 更新任务信息
        self.update_task_info()
        
        # 检查是否有更多任务需要处理
        if self.task_manager.is_running:
            # 分配更多任务
            self.assign_tasks()
            
            # 检查是否所有任务都已完成
            if self.task_manager.is_all_tasks_completed():
                # 所有任务完成
                QTimer.singleShot(500, self.finish_batch_process)
    
    def finish_batch_process(self):
        """完成批量处理"""
        self.log("\n" + "=" * 60)
        self.log("🎉 批量处理完成！")
        
        # 获取任务状态摘要
        status = self.task_manager.get_task_status_summary()
        self.log(f"📊 总任务数: {status['total']}")
        self.log(f"✅ 成功任务: {status['completed']}")
        self.log(f"❌ 失败任务: {status['failed']}")
        self.log("=" * 60)
        
        # 重置状态
        self.task_manager.is_running = False
        self.running_threads.clear()
        self.btn_run.setEnabled(True)
        self.btn_stop.setEnabled(False)
        self.btn_generate.setEnabled(True)
        self.btn_clear.setEnabled(True)
        self.update_task_info()
    
    def stop_batch_process(self):
        """停止批量处理"""
        reply = QMessageBox.question(
            self, "确认", "确定要停止批量处理吗？",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No
        )
        
        if reply == QMessageBox.Yes:
            # 停止所有运行中的线程
            for task_id, thread in list(self.running_threads.items()):
                if thread.isRunning():
                    thread.terminate()
                    thread.wait()
                del self.running_threads[task_id]
            
            # 重置状态
            self.task_manager.is_running = False
            self.running_threads.clear()
            self.btn_run.setEnabled(True)
            self.btn_stop.setEnabled(False)
            self.btn_generate.setEnabled(True)
            self.btn_clear.setEnabled(True)
            
            self.log("🛑 批量处理已停止")
            self.update_task_info()
    
    def clear_all(self):
        """清空所有设置"""
        reply = QMessageBox.question(
            self, "确认", "确定要清空所有设置吗？",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No
        )
        
        if reply == QMessageBox.Yes:
            self.base_audio_list.clear()
            self.ai_folder_list.clear()
            self.output_dir_edit.clear()
            self.task_manager.clear_tasks()
            self.log_area.clear()
            self.update_task_info()
            self.save_config()
    
    def log(self, msg):
        """记录日志"""
        self.log_area.append(msg)
        # 自动滚动到底部
        cursor = self.log_area.textCursor()
        cursor.movePosition(cursor.End)
        self.log_area.setTextCursor(cursor)
        self.log_area.ensureCursorVisible()
        QApplication.processEvents()  # 更新界面
    
    def update_base_slider_from_spin(self, value):
        """从原始音频数值框更新滑块"""
        self.base_vol_slider.blockSignals(True)
        self.base_vol_slider.setValue(int(value * 10))
        self.base_vol_slider.blockSignals(False)
    
    def update_base_spin_from_slider(self, value):
        """从原始音频滑块更新数值框"""
        self.base_vol_input.blockSignals(True)
        self.base_vol_input.setValue(value / 10.0)
        self.base_vol_input.blockSignals(False)
        self.save_config()
    
    def update_ai_slider_from_spin(self, value):
        """从AI音频数值框更新滑块"""
        self.ai_vol_slider.blockSignals(True)
        self.ai_vol_slider.setValue(int(value * 10))
        self.ai_vol_slider.blockSignals(False)
    
    def update_ai_spin_from_slider(self, value):
        """从AI音频滑块更新数值框"""
        self.ai_vol_input.blockSignals(True)
        self.ai_vol_input.setValue(value / 10.0)
        self.ai_vol_input.blockSignals(False)
        self.save_config()
    
    def list_drag_enter_event(self, event):
        """列表控件的拖入事件处理"""
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
    
    def list_drag_move_event(self, event):
        """列表控件的拖动移动事件处理"""
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
    
    def list_drop_event(self, event, is_audio=True):
        """列表控件的拖放事件处理"""
        if event.mimeData().hasUrls():
            urls = event.mimeData().urls()
            dropped_files = [url.toLocalFile() for url in urls]
            
            if is_audio:
                self.handle_audio_drop(dropped_files)
            else:
                self.handle_folder_drop(dropped_files)
    
    def dragEnterEvent(self, event):
        """处理拖入事件"""
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
    
    def dragMoveEvent(self, event):
        """处理拖动移动事件"""
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
    
    def dropEvent(self, event):
        """处理拖放事件"""
        if event.mimeData().hasUrls():
            urls = event.mimeData().urls()
            dropped_files = [url.toLocalFile() for url in urls]
            
            # 检查拖放位置，判断是音频列表还是文件夹列表
            target_widget = self.childAt(event.pos())
            
            # 查找父级列表
            current_widget = target_widget
            while current_widget and current_widget != self:
                if current_widget == self.base_audio_list:
                    self.handle_audio_drop(dropped_files)
                    return
                elif current_widget == self.ai_folder_list:
                    self.handle_folder_drop(dropped_files)
                    return
                current_widget = current_widget.parent()
    
    def handle_audio_drop(self, files):
        """处理拖放到音频列表的文件"""
        audio_extensions = ['.wav', '.mp3', '.flac', '.m4a', '.mp4', '.avi', '.mov', '.mkv', '.wmv']
        added_count = 0
        
        for file_path in files:
            if os.path.isfile(file_path):
                ext = os.path.splitext(file_path)[1].lower()
                if ext in audio_extensions:
                    # 检查是否已存在
                    exists = False
                    for i in range(self.base_audio_list.count()):
                        if self.base_audio_list.item(i).text() == file_path:
                            exists = True
                            break
                    if not exists:
                        self.base_audio_list.addItem(file_path)
                        added_count += 1
        
        if added_count > 0:
            # 根据添加的文件类型显示不同的消息
            self.log(f"📁 添加了 {added_count} 个音视频文件")
            self.save_config()
            self.update_task_info()
    
    def handle_folder_drop(self, files):
        """处理拖放到文件夹列表的文件"""
        added_count = 0
        
        for file_path in files:
            if os.path.isdir(file_path):
                # 检查是否已存在
                exists = False
                for i in range(self.ai_folder_list.count()):
                    if self.ai_folder_list.item(i).text() == file_path:
                        exists = True
                        break
                if not exists:
                    self.ai_folder_list.addItem(file_path)
                    added_count += 1
        
        if added_count > 0:
            self.log(f"📁 添加了 {added_count} 个AI文件夹")
            self.save_config()
            self.update_task_info()
    
    def save_config(self):
        """保存配置"""
        data = {
            'speed': self.speed_spin.value(),
            'base_volume_db': self.base_vol_input.value(),
            'ai_volume_db': self.ai_vol_input.value(),
            'format': self.format_combo.currentText(),
            'use_ffmpeg': self.ffmpeg_check.isChecked(),
            'output_dir': self.output_dir_edit.text(),
            'max_threads': self.max_thread_spin.value()
        }
        ConfigManager.save(data)

if __name__ == "__main__":
    app = QApplication(sys.argv)
    
    # 设置应用程序样式
    app.setStyle('Fusion')
    
    window = BatchMixApp()
    window.show()
    sys.exit(app.exec_())

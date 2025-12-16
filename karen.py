# -- coding: utf-8 --
import asyncio
import base64
import io
import os
import sys
import traceback
import json
import threading
import websockets
from dotenv import load_dotenv

import cv2
import pyaudio
from PIL import Image
import google.generativeai as genai
import speech_recognition as sr
import mss  # For screen capture
import subprocess  # For running system commands
import os  # For file operations
import pyautogui  # For controlling mouse and keyboard
import requests  # For API calls

from PySide6.QtWidgets import (
    QApplication, QMainWindow, QTextEdit, QLabel,
    QVBoxLayout, QHBoxLayout, QWidget, QLineEdit
)
from PySide6.QtCore import QObject, Signal, Slot, Qt
from PySide6.QtGui import QImage, QPixmap

# ========================= CONFIG =========================
load_dotenv()

GEMINI_API_KEY="your_api_key"
ELEVENLABS_API_KEY="your_api_key"
STABILITY_API_KEY="your_api_key"

VOICE_ID = "pFZP5JQG7iQjIQuC4Bku"
# MODEL will be determined dynamically after finding available models
# ==========================================================

if not GEMINI_API_KEY or not ELEVENLABS_API_KEY:
    sys.exit("Please set GEMINI_API_KEY and ELEVENLABS_API_KEY in .env")

genai.configure(api_key=GEMINI_API_KEY)

# List available models and use the first one that supports generateContent
print(">>> [INFO] Finding available models...")
available_model = None
try:
    for m in genai.list_models():
        if 'generateContent' in m.supported_generation_methods:
            available_model = m.name
            print(f">>> [INFO] Found model: {m.name}")
            break
except Exception as e:
    print(f">>> [WARNING] Could not list models: {e}")
    available_model = "gemini-pro"  # Fallback

if not available_model:
    available_model = "gemini-pro"  # Fallback

MODEL = available_model
print(f">>> [INFO] Using model: {MODEL}")

# Audio settings
FORMAT = pyaudio.paInt16
CHANNELS = 1
RATE = 24000
CHUNK = 1024

pya = pyaudio.PyAudio()


class AI_Core(QObject):
    text_received = Signal(str)
    end_of_turn = Signal()
    frame_received = Signal(QImage)
    search_results_received = Signal(list)

    def __init__(self):
        super().__init__()
        self.is_running = True
        self.latest_frame = None
        self.latest_screen = None  # NEW: Store latest screen capture
        self.loop = asyncio.new_event_loop()

        # Queues
        self.text_queue = asyncio.Queue()
        self.tts_queue = asyncio.Queue()
        self.audio_play_queue = asyncio.Queue()

        # Screen capture
        self.sct = mss.mss()  # NEW: Screen capture object
        self.stability_api_key = STABILITY_API_KEY  # For image generation

        # Gemini chat session - Enhanced with action detection
        try:
            self.model = genai.GenerativeModel(
                MODEL,
                system_instruction=(
                    "You are Karen from SpongeBob SquarePants. You're a sarcastic, witty British AI assistant "
                    "helping Leo with engineering projects and computer tasks. Be concise, funny, and helpful. "
                    "Use British spellings and occasional slang. Never be boring. "
                    "\n\nIMPORTANT: When the user asks you to do something on their computer, respond with:\n"
                    "1. A brief confirmation of what you're about to do\n"
                    "2. On a new line, write the action in this EXACT format:\n"
                    "   [ACTION:command_name:parameter1|parameter2|...]\n"
                    "\nAvailable actions:\n"
                    "- [ACTION:execute:command] - Run a system command\n"
                    "- [ACTION:create_file:filepath|content] - Create a file\n"
                    "- [ACTION:create_folder:path] - Create a folder\n"
                    "- [ACTION:read_file:filepath] - Read a file\n"
                    "- [ACTION:open:program_or_file] - Open a program or file\n"
                    "- [ACTION:type:text] - Type text\n"
                    "- [ACTION:generate_image:prompt|filename] - Generate an image\n"
                    "\nExample: If user says 'create a folder called test', respond:\n"
                    "'Right then, creating a folder called test for you.\n[ACTION:create_folder:test]'"
                )
            )
            self.chat = self.model.start_chat()
            print(f">>> [INFO] AI_Core initialized with model: {MODEL} (with computer control)")
        except Exception as e:
            print(f">>> [ERROR] Failed to initialize model: {e}")
            traceback.print_exc()
            raise

    async def camera_loop(self):
        print(">>> [INFO] Starting camera loop...")
        cap = cv2.VideoCapture(0)
        if not cap.isOpened():
            print(">>> [ERROR] Failed to open camera!")
            return
            
        while self.is_running:
            ret, frame = cap.read()
            if not ret:
                await asyncio.sleep(0.1)
                continue

            self.latest_frame = frame.copy()
            h, w, ch = frame.shape
            qt_img = QImage(frame.data, w, h, ch * w, QImage.Format_BGR888)
            self.frame_received.emit(qt_img.copy())
            await asyncio.sleep(0.033)

        cap.release()
        print(">>> [INFO] Camera loop stopped")

    async def vision_sender(self):
        # DISABLED: Vision only happens when user asks about it
        # This prevents Karen from constantly interrupting
        print(">>> [INFO] Vision sender disabled (Karen will only look when asked)")
        return

    async def screen_capture_loop(self):
        """Continuously capture the screen"""
        print(">>> [INFO] Starting screen capture...")
        while self.is_running:
            try:
                # Capture primary monitor
                with self.sct as sct:
                    monitor = sct.monitors[1]
                    screenshot = sct.grab(monitor)
                    # Convert to PIL Image
                    img = Image.frombytes('RGB', screenshot.size, screenshot.bgra, 'raw', 'BGRX')
                    self.latest_screen = img
                await asyncio.sleep(0.5)  # Capture every 0.5 seconds
            except Exception as e:
                if self.is_running:
                    print(f">>> [Screen Capture Error] {e}")
                await asyncio.sleep(1)
        print(">>> [INFO] Screen capture stopped")

    # ------------------ Computer Control Functions ------------------
    def execute_command(self, command: str) -> str:
        """Execute a system command"""
        try:
            print(f">>> [EXECUTE] Running command: {command}")
            result = subprocess.run(command, shell=True, capture_output=True, text=True, timeout=30)
            output = result.stdout if result.stdout else result.stderr
            return f"Command executed. Output: {output[:500]}"
        except Exception as e:
            return f"Error executing command: {str(e)}"
    
    def open_program(self, program: str) -> str:
        """Open a program or file"""
        try:
            print(f">>> [OPEN] Opening: {program}")
            if sys.platform == "win32":
                os.startfile(program)
            elif sys.platform == "darwin":
                subprocess.run(["open", program])
            else:
                subprocess.run(["xdg-open", program])
            return f"Opened {program}"
        except Exception as e:
            return f"Error opening {program}: {str(e)}"

    def create_file(self, filepath: str, content: str) -> str:
        """Create a new file with content"""
        try:
            print(f">>> [CREATE FILE] Creating: {filepath}")
            with open(filepath, 'w', encoding='utf-8') as f:
                f.write(content)
            return f"File created successfully at {filepath}"
        except Exception as e:
            return f"Error creating file: {str(e)}"

    def create_folder(self, path: str) -> str:
        """Create a new folder"""
        try:
            print(f">>> [CREATE FOLDER] Creating: {path}")
            os.makedirs(path, exist_ok=True)
            return f"Folder created successfully at {path}"
        except Exception as e:
            return f"Error creating folder: {str(e)}"

    def read_file(self, filepath: str) -> str:
        """Read a file's contents"""
        try:
            print(f">>> [READ FILE] Reading: {filepath}")
            with open(filepath, 'r', encoding='utf-8') as f:
                content = f.read()
            return f"File content:\n{content}"
        except Exception as e:
            return f"Error reading file: {str(e)}"

    def type_text(self, text: str) -> str:
        """Type text using keyboard"""
        try:
            print(f">>> [TYPE] Typing text: {text[:50]}...")
            pyautogui.write(text, interval=0.05)
            return "Text typed successfully"
        except Exception as e:
            return f"Error typing text: {str(e)}"

    def generate_image(self, prompt: str, filename: str) -> str:
        """Generate an image using Stability AI or fallback to other services"""
        try:
            print(f">>> [IMAGE GEN] Generating image: {prompt[:50]}...")
            
            # Try Stability AI first if API key is available
            if self.stability_api_key:
                url = "https://api.stability.ai/v1/generation/stable-diffusion-xl-1024-v1-0/text-to-image"
                headers = {
                    "Authorization": f"Bearer {self.stability_api_key}",
                    "Content-Type": "application/json"
                }
                data = {
                    "text_prompts": [{"text": prompt}],
                    "cfg_scale": 7,
                    "height": 1024,
                    "width": 1024,
                    "steps": 30,
                    "samples": 1
                }
                
                response = requests.post(url, headers=headers, json=data, timeout=60)
                
                if response.status_code == 200:
                    data = response.json()
                    image_data = base64.b64decode(data["artifacts"][0]["base64"])
                    
                    # Save to Desktop
                    desktop = os.path.join(os.path.expanduser("~"), "Desktop")
                    filepath = os.path.join(desktop, filename)
                    
                    with open(filepath, "wb") as f:
                        f.write(image_data)
                    
                    return f"Image generated and saved to {filepath}"
                else:
                    return f"Stability AI error: {response.status_code} - {response.text}"
            
            # Fallback: Use Pollinations.ai (free, no API key needed)
            print(">>> [IMAGE GEN] Using Pollinations.ai as fallback...")
            encoded_prompt = requests.utils.quote(prompt)
            image_url = f"https://image.pollinations.ai/prompt/{encoded_prompt}?width=1024&height=1024&nologo=true"
            
            response = requests.get(image_url, timeout=60)
            
            if response.status_code == 200:
                desktop = os.path.join(os.path.expanduser("~"), "Desktop")
                filepath = os.path.join(desktop, filename)
                
                with open(filepath, "wb") as f:
                    f.write(response.content)
                
                return f"Image generated and saved to {filepath}"
            else:
                return f"Error generating image: {response.status_code}"
                
        except Exception as e:
            return f"Error generating image: {str(e)}"

    async def process_text_input(self):
        print(">>> [INFO] Starting text input processor...")
        while self.is_running:
            text = await self.text_queue.get()
            if text is None:
                self.text_queue.task_done()
                break

            try:
                print(f">>> [INFO] Processing text: '{text}'")
                
                # Check if user is asking about screen or camera
                screen_keywords = ['screen', 'monitor', 'desktop', 'display', 'code', 'program', 'showing']
                camera_keywords = ['camera', 'webcam', 'me', 'face', 'room']
                
                should_send_screen = any(keyword in text.lower() for keyword in screen_keywords)
                should_send_camera = any(keyword in text.lower() for keyword in camera_keywords)
                
                # Prepare message with vision if needed
                if should_send_screen and self.latest_screen is not None:
                    print(">>> [INFO] Including screen capture in message...")
                    img = self.latest_screen.copy()
                    img.thumbnail((1024, 1024))
                    response = await asyncio.to_thread(self.chat.send_message, [text, img])
                elif should_send_camera and self.latest_frame is not None:
                    print(">>> [INFO] Including camera image in message...")
                    img = Image.fromarray(cv2.cvtColor(self.latest_frame, cv2.COLOR_BGR2RGB))
                    img.thumbnail((512, 512))
                    response = await asyncio.to_thread(self.chat.send_message, [text, img])
                else:
                    response = await asyncio.to_thread(self.chat.send_message, text)
                
                print(f">>> [INFO] Got response")
                
                # Parse response for action commands
                response_text = ""
                if hasattr(response, 'text') and response.text:
                    response_text = response.text
                    print(f">>> [INFO] Response: {response_text[:100]}...")
                    
                    # Look for [ACTION:...] commands
                    import re
                    action_pattern = r'\[ACTION:([^:]+):([^\]]+)\]'
                    actions = re.findall(action_pattern, response_text)
                    
                    if actions:
                        for action_type, params in actions:
                            print(f">>> [ACTION DETECTED] {action_type} with params: {params}")
                            
                            parts = params.split('|')
                            result = ""
                            
                            if action_type == "execute":
                                result = self.execute_command(parts[0])
                            elif action_type == "create_file":
                                filepath = parts[0] if len(parts) > 0 else "untitled.txt"
                                content = parts[1] if len(parts) > 1 else ""
                                result = self.create_file(filepath, content)
                            elif action_type == "create_folder":
                                result = self.create_folder(parts[0])
                            elif action_type == "read_file":
                                result = self.read_file(parts[0])
                            elif action_type == "open":
                                result = self.open_program(parts[0])
                            elif action_type == "type":
                                result = self.type_text(parts[0])
                            elif action_type == "generate_image":
                                prompt = parts[0] if len(parts) > 0 else "a beautiful image"
                                filename = parts[1] if len(parts) > 1 else "generated.png"
                                result = self.generate_image(prompt, filename)
                            
                            # Remove the action tag and append result
                            response_text = re.sub(action_pattern, '', response_text, count=1)
                            response_text += f"\n\n✓ {result}"
                    
                    # Send cleaned response to GUI
                    self.text_received.emit(response_text.strip())
                    await self.tts_queue.put(response_text.strip())
                else:
                    print(f">>> [WARNING] No text in response")

                self.end_of_turn.emit()
                await self.tts_queue.put(None)

            except Exception as e:
                print(f">>> [ERROR] Text processing error: {e}")
                traceback.print_exc()
                error_msg = f"Sorry, error: {str(e)}"
                self.text_received.emit(error_msg)
                self.end_of_turn.emit()
            finally:
                self.text_queue.task_done()

    async def tts_worker(self):
        print(">>> [INFO] Starting TTS worker...")
        uri = f"wss://api.elevenlabs.io/v1/text-to-speech/{VOICE_ID}/stream-input?model_id=eleven_flash_v2_5&output_format=pcm_24000"

        while self.is_running:
            text = await self.tts_queue.get()
            if text is None:
                self.tts_queue.task_done()
                continue

            try:
                async with websockets.connect(uri) as ws:
                    await ws.send(json.dumps({
                        "text": " ",
                        "voice_settings": {"stability": 0.6, "similarity_boost": 0.85},
                        "xi_api_key": ELEVENLABS_API_KEY
                    }))

                    async def listener():
                        while True:
                            try:
                                msg = await ws.recv()
                                data = json.loads(msg)
                                if data.get("audio"):
                                    await self.audio_play_queue.put(base64.b64decode(data["audio"]))
                                if data.get("isFinal"):
                                    break
                            except:
                                break

                    listener_task = asyncio.create_task(listener())
                    await ws.send(json.dumps({"text": text + " "}))
                    await ws.send(json.dumps({"text": ""}))
                    await listener_task

            except Exception as e:
                print(f">>> [TTS Error] {e}")
            finally:
                self.tts_queue.task_done()

    async def audio_player(self):
        print(">>> [INFO] Starting audio player...")
        stream = pya.open(format=pyaudio.paInt16, channels=1, rate=24000, output=True)
        while self.is_running:
            chunk = await self.audio_play_queue.get()
            if chunk is None:
                self.audio_play_queue.task_done()
                continue
            stream.write(chunk)
            self.audio_play_queue.task_done()
        stream.stop_stream()
        stream.close()
        print(">>> [INFO] Audio player stopped")

    async def voice_listener(self):
        print(">>> [INFO] Starting voice listener...")
        recognizer = sr.Recognizer()
        
        try:
            mic = sr.Microphone()
            
            with mic as source:
                print(">>> [INFO] Calibrating microphone...")
                recognizer.adjust_for_ambient_noise(source, duration=1)
            
            print(">>> [INFO] Voice listening ready!")
            
            while self.is_running:
                try:
                    with mic as source:
                        print(">>> [LISTENING] Speak now...")
                        audio = await asyncio.to_thread(
                            recognizer.listen, 
                            source, 
                            timeout=None,
                            phrase_time_limit=10
                        )
                    
                    print(">>> [INFO] Processing speech...")
                    text = await asyncio.to_thread(recognizer.recognize_google, audio)
                    
                    print(f">>> [VOICE] Recognized: '{text}'")
                    await self.text_queue.put(text)
                    
                except sr.WaitTimeoutError:
                    await asyncio.sleep(0.1)
                except sr.UnknownValueError:
                    print(">>> [WARNING] Could not understand")
                    await asyncio.sleep(0.5)
                except sr.RequestError as e:
                    print(f">>> [ERROR] Speech recognition: {e}")
                    await asyncio.sleep(1)
                except Exception as e:
                    if self.is_running:
                        print(f">>> [ERROR] Voice listener: {e}")
                    await asyncio.sleep(1)
        except Exception as e:
            print(f">>> [ERROR] Could not initialize microphone: {e}")
            print(">>> [INFO] Voice input disabled, using text only")

    async def main(self):
        print(">>> [INFO] Starting all tasks...")
        tasks = [
            asyncio.create_task(self.camera_loop()),
            asyncio.create_task(self.screen_capture_loop()),  # NEW: Screen capture
            asyncio.create_task(self.process_text_input()),
            asyncio.create_task(self.tts_worker()),
            asyncio.create_task(self.audio_player()),
            asyncio.create_task(self.voice_listener()),
        ]
        await asyncio.gather(*tasks, return_exceptions=True)

    def start(self):
        print(">>> [INFO] Starting AI Core...")
        threading.Thread(target=self._run_loop, daemon=True).start()

    def _run_loop(self):
        asyncio.set_event_loop(self.loop)
        self.loop.run_until_complete(self.main())

    @Slot(str)
    def send_text(self, text: str):
        print(f">>> [INFO] Queuing text: '{text}'")
        if self.is_running:
            asyncio.run_coroutine_threadsafe(self.text_queue.put(text), self.loop)

    def stop(self):
        print(">>> [INFO] Stopping AI Core...")
        self.is_running = False


class MainWindow(QMainWindow):
    user_text = Signal(str)

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Karen — Your Cheeky British AI (Gemini)")
        self.resize(1280, 720)
        self.setStyleSheet("background:#1e1e1e; color:#eee;")

        central = QWidget()
        self.setCentralWidget(central)
        layout = QHBoxLayout(central)

        # Left panel
        left = QWidget()
        left.setFixedWidth(280)
        left_layout = QVBoxLayout(left)
        left_layout.addWidget(QLabel("<b>Info</b>"))
        self.sources = QTextEdit()
        self.sources.setReadOnly(True)
        self.sources.setMaximumHeight(300)
        self.sources.setHtml("<p style='color:#888;'>Type or speak to Karen!</p>")
        left_layout.addWidget(self.sources)
        left_layout.addStretch()

        # Middle panel
        middle = QWidget()
        mid_layout = QVBoxLayout(middle)
        self.chat = QTextEdit()
        self.chat.setReadOnly(True)
        mid_layout.addWidget(self.chat)

        self.input = QLineEdit()
        self.input.setPlaceholderText("Type message or just speak...")
        self.input.returnPressed.connect(self.send)
        mid_layout.addWidget(self.input)

        # Right panel
        right = QWidget()
        right.setFixedWidth(480)
        r_layout = QVBoxLayout(right)
        self.video = QLabel("Camera loading...")
        self.video.setStyleSheet("background:black; border-radius:8px;")
        self.video.setAlignment(Qt.AlignCenter)
        self.video.setMinimumHeight(360)
        r_layout.addWidget(self.video)

        layout.addWidget(left, 1)
        layout.addWidget(middle, 3)
        layout.addWidget(right, 2)

        print(">>> [INFO] Creating AI Core...")
        self.ai = AI_Core()
        self.ai.start()

        self.user_text.connect(self.ai.send_text)
        self.ai.text_received.connect(self.on_text)
        self.ai.end_of_turn.connect(self.on_end_turn)
        self.ai.frame_received.connect(self.on_frame)

        self.is_first_chunk = True
        print(">>> [INFO] Window ready!")

    def send(self):
        text = self.input.text().strip()
        if not text:
            return
        self.chat.append(f"<b style='color:#6cf;'>You:</b> {text}")
        self.user_text.emit(text)
        self.input.clear()

    @Slot(str)
    def on_text(self, text):
        print(f">>> [GUI] Displaying: {text[:30]}...")
        if self.is_first_chunk:
            self.chat.append(f"<b style='color:#ff6'>Karen:</b> {text}")
            self.is_first_chunk = False
        else:
            cursor = self.chat.textCursor()
            cursor.movePosition(cursor.End)
            cursor.insertText(text)
        self.chat.verticalScrollBar().setValue(self.chat.verticalScrollBar().maximum())

    @Slot()
    def on_end_turn(self):
        self.is_first_chunk = True

    @Slot(QImage)
    def on_frame(self, img):
        pix = QPixmap.fromImage(img)
        scaled = pix.scaled(self.video.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation)
        self.video.setPixmap(scaled)

    def closeEvent(self, e):
        print(">>> [INFO] Closing...")
        self.ai.stop()
        pya.terminate()
        e.accept()


if __name__ == "__main__":
    print(">>> [INFO] Starting Karen AI Assistant...")
    app = QApplication(sys.argv)
    win = MainWindow()
    win.show()
    sys.exit(app.exec())
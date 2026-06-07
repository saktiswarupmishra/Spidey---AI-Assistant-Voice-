#!/usr/bin/env python3
import os
import sys
import json
import datetime
import fnmatch
import argparse
import re
import requests
import tempfile
import threading
import queue
import winsound
import sounddevice as sd
import soundfile as sf
import speech_recognition as sr
import pyttsx3
import pygame
from gtts import gTTS
from pathlib import Path

# Enforce UTF-8 stdout/stderr to avoid Windows charmap encoding issues with emojis
if sys.platform.startswith("win"):
    try:
        import ctypes
        # Set Windows console code page to UTF-8
        ctypes.windll.kernel32.SetConsoleOutputCP(65001)
        ctypes.windll.kernel32.SetConsoleCP(65001)
    except Exception:
        pass
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

# Try importing rich
try:
    from rich.console import Console
    from rich.panel import Panel
    from rich.table import Table
    from rich.columns import Columns
    from rich.markdown import Markdown
    from rich.theme import Theme
    from rich.prompt import Prompt
    from rich.progress import Progress, SpinnerColumn, TextColumn
except ImportError:
    print("Error: The 'rich' library is required to run Spidey-CLI.")
    print("Please install it using: pip install rich")
    sys.exit(1)

# Try importing google-genai
try:
    from google import genai
    from google.genai import types
    HAS_GENAI = True
except ImportError:
    HAS_GENAI = False

# Initialize console with a custom theme
custom_theme = Theme({
    "info": "dim cyan",
    "warning": "magenta",
    "error": "bold red",
    "success": "bold green",
    "spidey_red": "bold red",
    "spidey_blue": "bold blue",
})
console = Console(theme=custom_theme)


# ==========================================
# 1. CONFIGURATION MANAGER
# ==========================================
class ConfigManager:
    """Manages Spidey-CLI configuration settings stored locally."""
    def __init__(self):
        self.config_dir = Path.home()
        self.config_file = self.config_dir / ".spiderman_config.json"
        self.config = {
            "gemini_api_key": "AQ.Ab8RN6KPVXXqVnoJEllD-MDukYR0iHTRyCveO20c9MWoa-T0lQ",
            "gemini_model": "gemini-2.5-flash",
            "default_city": "New York",
            "spider_mode": True,
            "voice_enabled": True,
            "voice_language": "en-US"
        }
        self.load_config()

    def load_config(self):
        """Loads configuration from JSON file, falling back to defaults."""
        if self.config_file.exists():
            try:
                with open(self.config_file, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                    self.config.update(loaded)
            except Exception as e:
                console.print(f"[warning]Failed to load config file: {e}. Using defaults.[/warning]")
        
        # Override with environment variable if present
        env_key = os.environ.get("GEMINI_API_KEY")
        if env_key:
            self.config["gemini_api_key"] = env_key

    def save_config(self):
        """Saves current configuration to JSON file."""
        try:
            self.config_file.parent.mkdir(parents=True, exist_ok=True)
            with open(self.config_file, "w", encoding="utf-8") as f:
                json.dump(self.config, f, indent=4)
        except Exception as e:
            console.print(f"[error]Failed to save configuration: {e}[/error]")

    def get(self, key, default=None):
        return self.config.get(key, default)

    def set(self, key, value):
        self.config[key] = value
        self.save_config()


# ==========================================
# 2. NOTES MANAGER
# ==========================================
class NotesManager:
    """Handles CRUD operations for notes stored in a local JSON database."""
    def __init__(self):
        self.db_path = Path.home() / ".spiderman_notes.json"
        self.notes = []
        self.load_notes()

    def load_notes(self):
        """Loads notes from local JSON database."""
        if self.db_path.exists():
            try:
                with open(self.db_path, "r", encoding="utf-8") as f:
                    self.notes = json.load(f)
            except Exception as e:
                console.print(f"[warning]Failed to load notes: {e}[/warning]")
                self.notes = []
        else:
            self.notes = []

    def save_notes(self):
        """Saves current list of notes to JSON file."""
        try:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.db_path, "w", encoding="utf-8") as f:
                json.dump(self.notes, f, indent=4)
        except Exception as e:
            console.print(f"[error]Failed to save notes: {e}[/error]")

    def add_note(self, title, content, tags=None):
        """Adds a new note and saves database."""
        if not tags:
            tags = []
        elif isinstance(tags, str):
            tags = [t.strip() for t in tags.split(",") if t.strip()]

        next_id = max([n["id"] for n in self.notes], default=0) + 1
        note = {
            "id": next_id,
            "title": title,
            "content": content,
            "tags": tags,
            "created_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        }
        self.notes.append(note)
        self.save_notes()
        return note

    def list_notes(self, query=None):
        """Lists all notes, filtering by search query if provided."""
        if not query:
            return self.notes
        
        query = query.lower()
        results = []
        for n in self.notes:
            if (query in n["title"].lower() or 
                query in n["content"].lower() or 
                any(query in t.lower() for t in n.get("tags", []))):
                results.append(n)
        return results

    def get_note(self, note_id):
        """Retrieves a single note by ID."""
        for n in self.notes:
            if n["id"] == note_id:
                return n
        return None

    def delete_note(self, note_id):
        """Deletes a note by ID."""
        initial_len = len(self.notes)
        self.notes = [n for n in self.notes if n["id"] != note_id]
        if len(self.notes) < initial_len:
            self.save_notes()
            return True
        return False


# ==========================================
# 3. FILE SEARCH ENGINE
# ==========================================
class FileSearcher:
    """Performs fast directory crawls for matching files and text contents."""
    @staticmethod
    def search(pattern, directory=".", content_search=None):
        """Crawls directory matching pattern, and optionally searches contents."""
        results = []
        path_dir = Path(directory).resolve()
        
        if not path_dir.exists() or not path_dir.is_dir():
            return {"error": f"Directory '{directory}' does not exist or is not a directory."}

        # Directories to skip entirely to optimize performance
        skip_dirs = {
            ".git", "node_modules", ".venv", "venv", "env", 
            "__pycache__", "dist", "build", ".idea", ".vscode"
        }

        try:
            for root, dirs, files in os.walk(path_dir):
                # Prune directory list in-place so we don't crawl ignored folders
                dirs[:] = [d for d in dirs if d not in skip_dirs]

                for file in files:
                    # Match wildcard/glob or substring
                    if fnmatch.fnmatch(file, pattern) or pattern.lower() in file.lower():
                        filepath = Path(root) / file
                        
                        # Content search fallback
                        if content_search:
                            try:
                                with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
                                    if content_search.lower() not in f.read().lower():
                                        continue
                            except Exception:
                                continue

                        # Grab file stats
                        try:
                            stats = filepath.stat()
                            size = stats.st_size
                            mtime = stats.st_mtime
                        except Exception:
                            size = 0
                            mtime = 0

                        # Get relative path for easier reading
                        try:
                            rel_path = filepath.relative_to(path_dir)
                        except ValueError:
                            rel_path = filepath

                        results.append({
                            "name": file,
                            "path": str(rel_path),
                            "abs_path": str(filepath),
                            "size": size,
                            "modified": mtime
                        })
            return {"success": True, "files": results}
        except Exception as e:
            return {"error": f"Error scanning files: {e}"}

    @staticmethod
    def format_size(size_in_bytes):
        """Formats bytes into human readable size."""
        for unit in ["B", "KB", "MB", "GB"]:
            if size_in_bytes < 1024:
                return f"{size_in_bytes:.1f} {unit}"
            size_in_bytes /= 1024
        return f"{size_in_bytes:.1f} TB"

    @staticmethod
    def format_time(timestamp):
        """Formats unix timestamp to printable date string."""
        if timestamp == 0:
            return "Unknown"
        try:
            dt = datetime.datetime.fromtimestamp(timestamp)
            return dt.strftime("%Y-%m-%d %H:%M:%S")
        except Exception:
            return "Unknown"


# ==========================================
# 4. WEATHER CLIENT
# ==========================================
class WeatherClient:
    """Retrieves live meteorological data from wttr.in."""
    @staticmethod
    def get_weather(city):
        """Queries wttr.in JSON API for a given location."""
        url = f"https://wttr.in/{city}?format=j1"
        try:
            response = requests.get(url, timeout=10)
            if response.status_code != 200:
                return {"error": f"Location '{city}' not found or wttr.in is unavailable (HTTP {response.status_code})."}
            
            data = response.json()
            
            # Extract current weather conditions
            curr = data.get("current_condition", [{}])[0]
            temp_c = curr.get("temp_C", "N/A")
            temp_f = curr.get("temp_F", "N/A")
            feels_c = curr.get("FeelsLikeC", "N/A")
            feels_f = curr.get("FeelsLikeF", "N/A")
            humidity = curr.get("humidity", "N/A")
            wind_speed = curr.get("windspeedKmph", "N/A")
            desc = curr.get("weatherDesc", [{}])[0].get("value", "Unknown")
            
            # Extract location info
            area = data.get("nearest_area", [{}])[0]
            area_name = area.get("areaName", [{}])[0].get("value", city)
            country = area.get("country", [{}])[0].get("value", "")
            location_str = f"{area_name}, {country}" if country else area_name
            
            # Extract 3-day forecast
            forecasts = []
            for day in data.get("weather", [])[:3]:
                date_str = day.get("date", "N/A")
                min_c = day.get("mintempC", "N/A")
                max_c = day.get("maxtempC", "N/A")
                # Grab description from mid-day hourly slot
                hourly = day.get("hourly", [{}])
                mid_index = len(hourly) // 2
                day_desc = hourly[mid_index].get("weatherDesc", [{}])[0].get("value", "Unknown")
                
                forecasts.append({
                    "date": date_str,
                    "min_c": min_c,
                    "max_c": max_c,
                    "desc": day_desc
                })
                
            return {
                "success": True,
                "location": location_str,
                "temp_c": temp_c,
                "temp_f": temp_f,
                "feels_c": feels_c,
                "feels_f": feels_f,
                "humidity": humidity,
                "wind_speed": wind_speed,
                "desc": desc,
                "forecasts": forecasts
            }
        except Exception as e:
            return {"error": f"Failed to retrieve weather: {e}"}

    @staticmethod
    def get_emoji(desc):
        """Helper to assign a weather emoji to description string."""
        desc = desc.lower()
        if "sun" in desc or "clear" in desc:
            return "☀️"
        elif "cloud" in desc or "overcast" in desc:
            return "☁️"
        elif "mist" in desc or "fog" in desc or "haze" in desc:
            return "🌫️"
        elif "rain" in desc or "drizzle" in desc or "shower" in desc:
            return "🌧️"
        elif "snow" in desc or "sleet" in desc or "ice" in desc:
            return "❄️"
        elif "thunder" in desc or "storm" in desc:
            return "⛈️"
        return "🌈"


# ==========================================
# 5. AI ENGINE (GEMINI INTEGRATION)
# ==========================================
class AIEngine:
    """Drives natural language query routing and conversational chat using Gemini."""
    def __init__(self, api_key=None, spider_mode=True, model="gemini-2.5-flash", config_manager=None):
        self.api_key = api_key
        self.spider_mode = spider_mode
        self.model = model
        self.config_manager = config_manager
        self.client = None
        self.chat_session = None
        
        if HAS_GENAI and api_key:
            try:
                self.client = genai.Client(api_key=api_key)
            except Exception as e:
                console.print(f"[error]Failed to initialize Gemini Client: {e}[/error]")

    def has_api(self):
        """Checks if the Gemini client is active."""
        return self.client is not None

    def _execute_with_fallback(self, func, *args, **kwargs):
        """Executes a genai function. If 429 occurs, tries fallback models."""
        try:
            return func(self.model, *args, **kwargs)
        except Exception as e:
            err_str = str(e)
            if "429" in err_str or "RESOURCE_EXHAUSTED" in err_str:
                console.print(f"[warning]🕷️ Quota limit reached on '{self.model}'. Activating fallback web-shooters...[/warning]")
                candidates = [m for m in ["gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-3.1-flash-lite"] if m != self.model]
                for candidate in candidates:
                    try:
                        console.print(f"[info]Trying fallback model '{candidate}'...[/info]")
                        res = func(candidate, *args, **kwargs)
                        self.model = candidate
                        if self.config_manager:
                            self.config_manager.set("gemini_model", candidate)
                        console.print(f"[success]✓ Switched to fallback model '{candidate}' successfully.[/success]")
                        return res
                    except Exception as fallback_err:
                        fallback_err_str = str(fallback_err)
                        if "429" in fallback_err_str or "RESOURCE_EXHAUSTED" in fallback_err_str:
                            continue
                        continue
                raise e
            else:
                raise e

    def parse_command(self, query):
        """Converts user natural language input to structured JSON actions."""
        if not self.has_api():
            return self._offline_parse(query)

        system_prompt = """You are the natural language command parser for Spidey-CLI, an AI command line assistant.
Your task is to parse the user's natural language request into a structured JSON command.
You must respond ONLY with a valid JSON object. Do not include any markdown formatting or surrounding text, just the raw JSON.

Available actions:
1. Search files:
   {"action": "search_files", "params": {"pattern": "<glob_pattern_or_substring>", "directory": "<dir_path_default_dot>"}}
2. Weather lookup:
   {"action": "weather", "params": {"city": "<city_name>"}}
3. Add a note:
   {"action": "notes_add", "params": {"title": "<title>", "content": "<content>", "tags": ["<tag1>", "<tag2>"]}}
4. List or search notes:
   {"action": "notes_list", "params": {"query": "<optional_search_query>"}}
5. View a specific note:
   {"action": "notes_view", "params": {"id": <note_id_integer>}}
6. Delete a specific note:
   {"action": "notes_delete", "params": {"id": <note_id_integer>}}
7. General AI Chat (if the query is just a question, comment, or chat topic, not mapping to a command above):
   {"action": "chat", "params": {"message": "<chat_query>"}}

Examples:
User: "find files with extension py in the src folder"
Response: {"action": "search_files", "params": {"pattern": "*.py", "directory": "./src"}}

User: "how is the weather in Paris today?"
Response: {"action": "weather", "params": {"city": "Paris"}}

User: "remind me to buy groceries tomorrow and tag it shopping,todo"
Response: {"action": "notes_add", "params": {"title": "Buy groceries tomorrow", "content": "Remind me to buy groceries tomorrow", "tags": ["shopping", "todo"]}}

User: "show my notes about python"
Response: {"action": "notes_list", "params": {"query": "python"}}

User: "delete note 3"
Response: {"action": "notes_delete", "params": {"id": 3}}

User: "Who is Spider-Man?"
Response: {"action": "chat", "params": {"message": "Who is Spider-Man?"}}
"""
        def _call_generate(model_name):
            config = types.GenerateContentConfig(
                response_mime_type="application/json",
                system_instruction=system_prompt,
                temperature=0.1
            )
            return self.client.models.generate_content(
                model=model_name,
                contents=query,
                config=config
            )

        try:
            response = self._execute_with_fallback(_call_generate)
            text = response.text.strip()
            
            # Clean markdown JSON wrapping if present
            if text.startswith("```"):
                lines = text.split("\n")
                if lines[0].startswith("```"):
                    lines = lines[1:]
                if lines[-1].startswith("```"):
                    lines = lines[:-1]
                text = "\n".join(lines).strip()
                
            return json.loads(text)
        except Exception:
            # Fallback to local regex-based parsing if anything goes wrong
            return self._offline_parse(query)

    def _offline_parse(self, query):
        """Regex and keyword command mapper when Gemini API is unavailable."""
        query_lower = query.lower().strip()
        
        # 1. Weather
        weather_match = re.search(r'(?:weather|temp|temperature|forecast) (?:in|at|for\s+)?([a-zA-Z\s\.\-]+)', query_lower)
        if weather_match:
            city = weather_match.group(1).strip()
            city = re.sub(r'\b(today|tomorrow|now|this week)\b', '', city).strip()
            return {"action": "weather", "params": {"city": city.title()}}
        
        # 2. Add Note
        # e.g., create a note titled "Shopping List" with content "milk, eggs"
        note_add_match = re.search(
            r'(?:create|add|new|write|make) (?:a\s+)?note\s+(?:titled|called\s+)?[\'"]([^\'"]+)[\'"](?:\s+with\s+content\s+[\'"]([^\'"]+)[\'"])?', 
            query, re.IGNORECASE
        )
        if note_add_match:
            title = note_add_match.group(1)
            content = note_add_match.group(2) or title
            tags = []
            tags_match = re.search(r'tags?\s+([a-zA-Z0-9,\s]+)', query, re.IGNORECASE)
            if tags_match:
                tags = [t.strip() for t in tags_match.group(1).split(",") if t.strip()]
            return {"action": "notes_add", "params": {"title": title, "content": content, "tags": tags}}
        
        # simpler add note: "add note check out python cli"
        if "add note" in query_lower or "create note" in query_lower:
            content = re.sub(r'^(add|create)\s+note\s*(:|\bto\b|\babout\b)?\s*', '', query, flags=re.IGNORECASE).strip()
            words = content.split()
            title = " ".join(words[:4]) if words else "New Note"
            return {"action": "notes_add", "params": {"title": title, "content": content, "tags": ["offline"]}}

        # 3. View Note
        view_note_match = re.search(r'(?:view|show|read|open) note\s+(\d+)', query_lower)
        if view_note_match:
            return {"action": "notes_view", "params": {"id": int(view_note_match.group(1))}}
            
        # 4. Delete Note
        delete_note_match = re.search(r'(?:delete|remove|destroy) note\s+(\d+)', query_lower)
        if delete_note_match:
            return {"action": "notes_delete", "params": {"id": int(delete_note_match.group(1))}}
            
        # 5. List Notes
        if any(k in query_lower for k in ["list notes", "show notes", "show my notes", "get notes", "list all notes"]):
            return {"action": "notes_list", "params": {"query": None}}
            
        if "note" in query_lower and any(k in query_lower for k in ["find", "search", "filter"]):
            search_query = re.sub(r'.*(find|search|filter)\s+notes?\s+(for|about|matching|with)?\s*', '', query_lower).strip()
            return {"action": "notes_list", "params": {"query": search_query}}

        # 6. File search
        file_search_match = re.search(r'(?:find|search)\s+(?:for\s+)?(?:all\s+)?(?:files?\s+)?(?:named|matching|with\s+name\s+)?([^\s]+)', query_lower)
        if file_search_match:
            pattern = file_search_match.group(1).strip('\'"')
            directory = "."
            dir_match = re.search(r'(?:in|under)\s+(?:the\s+)?(?:directory|folder\s+)?([a-zA-Z0-9_\-\./]+)', query_lower)
            if dir_match:
                directory = dir_match.group(1)
            if pattern == "python":
                pattern = "*.py"
            return {"action": "search_files", "params": {"pattern": pattern, "directory": directory}}

        # 7. Default to chat/unknown
        return {"action": "chat", "params": {"message": query}}

    def start_chat(self):
        """Initializes a new interactive chat session."""
        if not self.has_api():
            return None

        # Build Spider-Man styled system instructions
        persona = (
            "You are Spidey-CLI, a brilliant, witty AI terminal assistant with the persona of Spider-Man. "
            "Keep responses helpful, direct, developer-focused, and insert occasional web-slinging jokes or references. "
            "Use Markdown formatting generously for code and tables. "
            "IMPORTANT: If the user requests content in non-Latin scripts (like Odia, Hindi, Bengali, etc.), "
            "always provide the native text first, and then provide a clear, phonetic English transliteration "
            "directly below it, as legacy terminal renderers often distort non-Latin glyphs."
        ) if self.spider_mode else (
            "You are a helpful, direct, and professional AI terminal assistant. Use Markdown formatting for code and tables. "
            "IMPORTANT: If the user requests content in non-Latin scripts (like Odia, Hindi, Bengali, etc.), "
            "always provide the native text first, and then provide a clear, phonetic English transliteration "
            "directly below it, as legacy terminal renderers often distort non-Latin glyphs."
        )

        def _call_start_chat(model_name):
            config = types.GenerateContentConfig(
                system_instruction=persona,
                temperature=0.7
            )
            return self.client.chats.create(
                model=model_name,
                config=config
            )

        try:
            self.chat_session = self._execute_with_fallback(_call_start_chat)
            return self.chat_session
        except Exception as e:
            console.print(f"[error]Failed to start chat session: {e}[/error]")
            return None

    def send_chat_message(self, message):
        """Sends a message to the active chat session."""
        if not self.has_api():
            return (
                "*(Spider-Signal Offline)* Hey there! I'd love to chat, but my web-shooters (Gemini API Key) are dry! "
                "Set your API key with `/config set gemini_api_key <key>` or set the `GEMINI_API_KEY` environment variable."
            )
        
        if not self.chat_session:
            self.start_chat()
            if not self.chat_session:
                return "*(Static)* Failed to establish a chat session."
            
        try:
            response = self.chat_session.send_message(message)
            return response.text
        except Exception as e:
            err_str = str(e)
            if "429" in err_str or "RESOURCE_EXHAUSTED" in err_str:
                console.print(f"[warning]🕷️ Quota limit reached on '{self.model}'. Activating fallback web-shooters...[/warning]")
                candidates = [m for m in ["gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-3.1-flash-lite"] if m != self.model]
                
                # Extract history if possible
                history = None
                try:
                    history = self.chat_session.get_history()
                except Exception:
                    pass
                
                for candidate in candidates:
                    try:
                        console.print(f"[info]Trying fallback model '{candidate}'...[/info]")
                        persona = (
                            "You are Spidey-CLI, a brilliant, witty AI terminal assistant with the persona of Spider-Man. "
                            "Keep responses helpful, direct, developer-focused, and insert occasional web-slinging jokes or references. "
                            "Use Markdown formatting generously for code and tables. "
                            "IMPORTANT: If the user requests content in non-Latin scripts (like Odia, Hindi, Bengali, etc.), "
                            "always provide the native text first, and then provide a clear, phonetic English transliteration "
                            "directly below it, as legacy terminal renderers often distort non-Latin glyphs."
                        ) if self.spider_mode else (
                            "You are a helpful, direct, and professional AI terminal assistant. Use Markdown formatting for code and tables. "
                            "IMPORTANT: If the user requests content in non-Latin scripts (like Odia, Hindi, Bengali, etc.), "
                            "always provide the native text first, and then provide a clear, phonetic English transliteration "
                            "directly below it, as legacy terminal renderers often distort non-Latin glyphs."
                        )
                        config_obj = types.GenerateContentConfig(
                            system_instruction=persona,
                            temperature=0.7
                        )
                        new_session = self.client.chats.create(
                            model=candidate,
                            config=config_obj,
                            history=history
                        )
                        response = new_session.send_message(message)
                        self.model = candidate
                        self.chat_session = new_session
                        if self.config_manager:
                            self.config_manager.set("gemini_model", candidate)
                        console.print(f"[success]✓ Switched to fallback model '{candidate}' successfully.[/success]")
                        return response.text
                    except Exception as fallback_err:
                        fallback_err_str = str(fallback_err)
                        if "429" in fallback_err_str or "RESOURCE_EXHAUSTED" in fallback_err_str:
                            continue
                        continue
                return f"*(Static)* Error communicating with Gemini: {e}"
            else:
                return f"*(Static)* Error communicating with Gemini: {e}"


# ==========================================
# 6. COMMAND EXECUTION DISPATCHER
# ==========================================
class CommandDispatcher:
    """Matches structured action JSONs to core class methods and displays outputs."""
    def __init__(self, config, notes, searcher, weather, ai):
        self.config = config
        self.notes = notes
        self.searcher = searcher
        self.weather = weather
        self.ai = ai

    def dispatch(self, parsed_action):
        """Runs the action described in the parsed JSON dict."""
        action = parsed_action.get("action")
        params = parsed_action.get("params", {})

        if action == "search_files":
            self.run_file_search(params.get("pattern", "*"), params.get("directory", "."))
        elif action == "weather":
            self.run_weather_lookup(params.get("city", self.config.get("default_city")))
        elif action == "notes_add":
            self.run_notes_add(params.get("title"), params.get("content"), params.get("tags"))
        elif action == "notes_list":
            self.run_notes_list(params.get("query"))
        elif action == "notes_view":
            self.run_notes_view(params.get("id"))
        elif action == "notes_delete":
            self.run_notes_delete(params.get("id"))
        elif action == "chat":
            self.run_chat_one_off(params.get("message"))
        else:
            console.print("[error]Unknown action mapped by parser. Please try a different query.[/error]")

    def run_file_search(self, pattern, directory):
        """Performs file search and prints a rich table of matches."""
        console.print(f"[info]Searching for '{pattern}' in '{directory}'...[/info]")
        res = self.searcher.search(pattern, directory)
        
        if "error" in res:
            console.print(f"[error]{res['error']}[/error]")
            return
            
        files = res["files"]
        if not files:
            console.print("[warning]No matching files found.[/warning]")
            return

        table = Table(title=f"Search Results: {len(files)} matches", border_style="cyan")
        table.add_column("File Name", style="bold yellow")
        table.add_column("Relative Path", style="dim green")
        table.add_column("Size", justify="right", style="magenta")
        table.add_column("Last Modified", justify="center", style="blue")

        for f in files:
            table.add_row(
                f["name"],
                f["path"],
                self.searcher.format_size(f["size"]),
                self.searcher.format_time(f["modified"])
            )
        
        console.print(table)

    def run_weather_lookup(self, city):
        """Performs weather lookup and prints a beautiful status card."""
        # Visual progress spinner
        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            transient=True
        ) as progress:
            progress.add_task(description=f"Spinning up weather radars for {city}...", total=None)
            res = self.weather.get_weather(city)

        if "error" in res:
            console.print(f"[error]{res['error']}[/error]")
            return

        # Main Current Weather Panel
        w_emoji = self.weather.get_emoji(res["desc"])
        
        details_table = Table.grid(padding=(0, 2))
        details_table.add_column(style="bold cyan")
        details_table.add_column(style="white")
        details_table.add_row("Condition:", f"{w_emoji} {res['desc']}")
        details_table.add_row("Temperature:", f"{res['temp_c']}°C / {res['temp_f']}°F")
        details_table.add_row("Feels Like:", f"{res['feels_c']}°C / {res['feels_f']}°F")
        details_table.add_row("Humidity:", f"{res['humidity']}%")
        details_table.add_row("Wind Speed:", f"{res['wind_speed']} km/h")

        # 3-Day Forecast Table
        fore_table = Table(title="3-Day Forecast", show_header=True, header_style="bold magenta", border_style="dim")
        fore_table.add_column("Date", style="bold yellow")
        fore_table.add_column("Range", justify="center", style="cyan")
        fore_table.add_column("Condition", style="white")

        for f in res["forecasts"]:
            f_emoji = self.weather.get_emoji(f["desc"])
            fore_table.add_row(
                f["date"],
                f"{f['min_c']}°C - {f['max_c']}°C",
                f"{f_emoji} {f['desc']}"
            )

        # Assemble the UI components
        main_layout = Table.grid(padding=1)
        main_layout.add_row(details_table)
        main_layout.add_row("")
        main_layout.add_row(fore_table)

        panel = Panel(
            main_layout,
            title=f"🕷️ Weather Report: [bold yellow]{res['location']}[/bold yellow] 🕸️",
            border_style="bold red" if self.config.get("spider_mode") else "bold blue",
            expand=False
        )
        console.print(panel)

    def run_notes_add(self, title, content, tags):
        """Adds a note and displays confirmation."""
        if not title:
            title = Prompt.ask("Enter Note Title")
        if not content:
            content = Prompt.ask("Enter Note Content")
            
        note = self.notes.add_note(title, content, tags)
        
        tags_str = ", ".join(note["tags"]) if note["tags"] else "None"
        note_info = Table.grid(padding=(0, 1))
        note_info.add_row("[bold cyan]ID:[/bold cyan]", str(note["id"]))
        note_info.add_row("[bold cyan]Title:[/bold cyan]", note["title"])
        note_info.add_row("[bold cyan]Created:[/bold cyan]", note["created_at"])
        note_info.add_row("[bold cyan]Tags:[/bold cyan]", tags_str)
        
        console.print(Panel(
            note_info,
            title="[success]✓ Note Added Successfully[/success]",
            border_style="green",
            expand=False
        ))

    def run_notes_list(self, query=None):
        """Lists notes in a beautiful table."""
        notes_list = self.notes.list_notes(query)
        if not notes_list:
            if query:
                console.print(f"[warning]No notes found matching '{query}'.[/warning]")
            else:
                console.print("[warning]No notes found. Add one using '/notes add'.[/warning]")
            return

        title_str = f"Notes DB: Matches for '{query}'" if query else "Notes Database"
        table = Table(title=title_str, border_style="yellow")
        table.add_column("ID", justify="center", style="bold cyan")
        table.add_column("Title", style="bold white")
        table.add_column("Tags", style="dim green")
        table.add_column("Created At", justify="center", style="blue")

        for n in notes_list:
            tags_str = ", ".join(n.get("tags", [])) if n.get("tags") else "-"
            table.add_row(
                str(n["id"]),
                n["title"],
                tags_str,
                n["created_at"]
            )
        console.print(table)

    def run_notes_view(self, note_id):
        """Displays a specific note inside a styled card."""
        if not note_id:
            try:
                note_id = int(Prompt.ask("Enter Note ID to view"))
            except ValueError:
                console.print("[error]Invalid note ID. Must be an integer.[/error]")
                return

        note = self.notes.get_note(note_id)
        if not note:
            console.print(f"[error]Note ID {note_id} not found.[/error]")
            return

        tags_str = ", ".join(note.get("tags", [])) if note.get("tags") else "None"
        
        # Build note card content
        card_content = f"[bold cyan]Created At:[/bold cyan] {note['created_at']}\n"
        card_content += f"[bold cyan]Tags:[/bold cyan] {tags_str}\n"
        card_content += f"--------------------------------------------------\n\n"
        card_content += note["content"]

        panel = Panel(
            card_content,
            title=f"[bold yellow]Note #{note['id']}: {note['title']}[/bold yellow]",
            border_style="cyan",
            expand=False
        )
        console.print(panel)

    def run_notes_delete(self, note_id):
        """Deletes a specific note and outputs confirmation."""
        if not note_id:
            try:
                note_id = int(Prompt.ask("Enter Note ID to delete"))
            except ValueError:
                console.print("[error]Invalid note ID. Must be an integer.[/error]")
                return

        success = self.notes.delete_note(note_id)
        if success:
            console.print(f"[success]✓ Note #{note_id} deleted successfully.[/success]")
        else:
            console.print(f"[error]Note #{note_id} not found.[/error]")

    def run_chat_one_off(self, message):
        """Executes a single chat query and prints response."""
        if not message:
            console.print("[error]No message provided to chat.[/error]")
            return

        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            transient=True
        ) as progress:
            progress.add_task(description="Web-slinging thoughts to Gemini...", total=None)
            response_text = self.ai.send_chat_message(message)

        console.print(Panel(
            Markdown(response_text),
            title="🕷️ Spidey-CLI Response 🕸️",
            border_style="red" if self.config.get("spider_mode") else "blue"
        ))
        speak_if_enabled(self.config, response_text)


# ==========================================
# 6.5. VOICE INTERACTION MODULES
# ==========================================
def odia_to_deva(text):
    """Transliterates Odia Unicode characters to Devanagari script for Hindi TTS voice synthesis."""
    # Special character mapping for letters that do not map directly by subtracting 0x0200
    special_map = {
        '\u0b71': '\u0935',  # ୱ (Wa) -> व
        '\u0b5f': '\u092f',  # ୟ (Ya) -> य
    }
    res = []
    for c in text:
        if c in special_map:
            res.append(special_map[c])
        else:
            ord_c = ord(c)
            # Odia Unicode block is 0x0B00 to 0x0B7F.
            # Devanagari Unicode block is 0x0900 to 0x097F.
            # Most aligned characters differ exactly by 0x0200.
            if 0x0b00 <= ord_c <= 0x0b7f:
                res.append(chr(ord_c - 0x0200))
            else:
                res.append(c)
    return ''.join(res)


def clean_for_tts(text, lang="en", is_odia=False):
    """Clean markdown formatting, code blocks, and filter appropriate lines for speech."""
    # Remove code blocks
    text = re.sub(r'```[\s\S]*?```', '[Code block omitted]', text)
    # Remove single backticks
    text = text.replace('`', '')
    # Remove markdown formatting characters
    text = re.sub(r'[*#_~\-+>]', '', text)
    # Replace links with text
    text = re.sub(r'\[([^\]]+)\]\([^\)]+\)', r'\1', text)
    
    lines = text.split("\n")
    cleaned_lines = []
    
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        
        # If we are speaking Odia, filter to keep lines containing Odia script
        if is_odia:
            if re.search(r'[\u0b00-\u0b7f]', stripped):
                cleaned_lines.append(stripped)
        # If we are speaking Hindi, filter to keep lines containing Devanagari script
        elif lang == "hi":
            if re.search(r'[\u0900-\u097f]', stripped):
                cleaned_lines.append(stripped)
        # Otherwise (English), filter out lines that contain a high percentage of non-ASCII characters
        else:
            non_ascii_count = sum(1 for c in stripped if ord(c) > 127)
            if len(stripped) > 0 and (non_ascii_count / len(stripped)) > 0.15:
                continue
            cleaned_lines.append(stripped)
            
    return "\n".join(cleaned_lines).strip()


# Thread-safe global speech queue system
_speech_queue = queue.Queue()
_speech_thread = None
_speech_stop_event = threading.Event()
_current_speech_session = 0
_speech_lock = threading.Lock()


def _speak_chunk(session_id, config, text_chunk, lang, is_odia):
    """Synthesizes and plays a single sentence/chunk of text."""
    try:
        if not text_chunk:
            return

        if is_odia:
            text_chunk = odia_to_deva(text_chunk)

        # Build a temporary file for gTTS audio
        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as f:
            temp_filename = f.name
            
        # Generate speech using gTTS
        tts = gTTS(text=text_chunk, lang=lang)
        tts.save(temp_filename)
        
        # Verify the session is still active before playing
        with _speech_lock:
            if session_id != _current_speech_session or _speech_stop_event.is_set():
                if os.path.exists(temp_filename):
                    os.remove(temp_filename)
                return

        if not pygame.mixer.get_init():
            pygame.mixer.init()
            
        # Stop any currently playing audio
        pygame.mixer.music.stop()
        pygame.mixer.music.load(temp_filename)
        pygame.mixer.music.play()
        
        while pygame.mixer.music.get_busy() and not _speech_stop_event.is_set():
            # Stop playing if a new speech session has pre-empted this one
            with _speech_lock:
                if session_id != _current_speech_session:
                    pygame.mixer.music.stop()
                    break
            pygame.time.Clock().tick(10)
            
        try:
            pygame.mixer.music.unload()
        except Exception:
            pass
        
        if os.path.exists(temp_filename):
            try:
                os.remove(temp_filename)
            except Exception:
                pass
                
    except Exception as e:
        # Fallback to local offline pyttsx3 engine
        try:
            engine = pyttsx3.init()
            engine.say(text_chunk)
            engine.runAndWait()
        except Exception:
            pass


def _speech_worker():
    """Background loop that processes enqueued speech chunks sequentially."""
    global _current_speech_session
    while not _speech_stop_event.is_set():
        try:
            # Block waiting for items in the queue
            item = _speech_queue.get(timeout=0.5)
            if item is None:
                break
            
            session_id, config, text_chunk, lang, is_odia = item
            
            # Check if this chunk is from the active session
            with _speech_lock:
                is_active = (session_id == _current_speech_session)
                
            if is_active:
                _speak_chunk(session_id, config, text_chunk, lang, is_odia)
            
            _speech_queue.task_done()
        except queue.Empty:
            continue
        except Exception:
            pass


def start_speech_thread():
    """Ensures the background worker thread is active."""
    global _speech_thread
    if _speech_thread is None or not _speech_thread.is_alive():
        _speech_stop_event.clear()
        _speech_thread = threading.Thread(target=_speech_worker, daemon=True)
        _speech_thread.start()


def speak_text(config, text, sync=False):
    """Queue-based sentence-by-sentence text speaker to achieve low-latency vocal responses."""
    global _current_speech_session
    
    start_speech_thread()
    
    # 1. Increment session to preempt/cancel any running speech
    with _speech_lock:
        _current_speech_session += 1
        session_id = _current_speech_session
        
        # Drain the current queue
        while not _speech_queue.empty():
            try:
                _speech_queue.get_nowait()
                _speech_queue.task_done()
            except Exception:
                pass
                
        # Stop active playback instantly
        if pygame.mixer.get_init():
            pygame.mixer.music.stop()

    # 2. Determine language and clean the entire text first
    has_odia = bool(re.search(r'[\u0b00-\u0b7f]', text))
    has_deva = bool(re.search(r'[\u0900-\u097f]', text))
    
    is_odia = False
    lang = "en"
    config_lang = config.get("voice_language", "en-US").lower()
    
    if has_odia:
        is_odia = True
        lang = "hi"
    elif has_deva:
        lang = "hi"
    elif config_lang.startswith("hi"):
        lang = "hi"
    elif config_lang.startswith("or"):
        # Config is Odia, but no Odia text was detected.
        # Check if there is Hindi text, otherwise default to English.
        lang = "hi" if has_deva else "en"
    else:
        lang = "en"
        
    cleaned_text = clean_for_tts(text, lang=lang, is_odia=is_odia)
    if not cleaned_text:
        return

    # 3. Split response text into sentences for streaming/chunking
    # Split by periods, exclamation marks, question marks, and Hindi/Odia danda (।)
    raw_chunks = re.split(r'(?<=[.!?।\n])\s+', cleaned_text)
    sentences = [c.strip() for c in raw_chunks if c.strip()]
    
    if not sentences:
        return

    # 4. Enqueue the sentences
    for sentence in sentences:
        _speech_queue.put((session_id, config, sentence, lang, is_odia))
        
    # 5. If synchronous, wait for all chunks in the queue to finish playing
    if sync:
        _speech_queue.join()


def speak_if_enabled(config, text):
    """Speaks the response text asynchronously if voice_enabled is set to True in config."""
    if config.get("voice_enabled", False):
        speak_text(config, text, sync=False)


def run_voice_loop(config, notes, searcher, weather, ai, dispatcher):
    """Enters a hands-free voice loop where Spidey-CLI listens and speaks."""
    import tempfile
    import numpy as np
    
    console.print("\n[bold red]🎙️  VOICE LOOP ACTIVATED[/bold red]")
    console.print("[dim cyan]Speak after the beep. Say 'exit' or 'quit' to exit voice mode.[/dim cyan]")
    console.print(f"[dim cyan]Current Speech Language: {config.get('voice_language', 'en-US')} (Use '/config set voice_language or-IN' for Odia, 'hi-IN' for Hindi)[/dim cyan]\n")
    
    def speak(text):
        speak_text(config, text, sync=True)

    speak("Voice mode activated. What can I do for you today?")
    recognizer = sr.Recognizer()

    while True:
        try:
            # Play beep sound
            try:
                winsound.Beep(1000, 150)
            except Exception:
                pass
            
            console.print("[bold yellow]Listening...[/bold yellow]")
            
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
                temp_filename = f.name

            user_speech = ""
            try:
                # Record for 5 seconds
                fs = 16000
                duration = 5
                recording = sd.rec(int(duration * fs), samplerate=fs, channels=1, dtype='int16')
                sd.wait()
                sf.write(temp_filename, recording, fs)

                # Check max amplitude to make sure mic is actually working/picking up sound
                max_amp = np.max(np.abs(recording))
                if max_amp < 150:
                    console.print("[warning]⚠️  Microphone input is extremely quiet or silent. Please check your mic connection and settings.[/warning]")

                # Transcribe
                with sr.AudioFile(temp_filename) as source:
                    audio_data = recognizer.record(source)
                
                try:
                    lang = config.get("voice_language", "en-US")
                    user_speech = recognizer.recognize_google(audio_data, language=lang).strip()
                    console.print(f"🎙️  [bold red]You (Voice)[/bold red] [white]>[/white] {user_speech}")
                except sr.UnknownValueError:
                    console.print("[dim](No speech detected or could not understand)[/dim]")
                    continue
                except sr.RequestError as re:
                    console.print(f"[error]Google Speech Recognition request error: {re}[/error]")
                    speak("Sorry, I had trouble reaching the speech recognition service.")
                    break

            finally:
                if os.path.exists(temp_filename):
                    try:
                        os.remove(temp_filename)
                    except Exception:
                        pass

            if not user_speech:
                continue

            if user_speech.lower() in ["exit", "quit", "exit voice mode", "stop", "bye"]:
                speak("Exiting voice mode. Goodbye!")
                console.print("[info]Exited Voice Mode. Back to Command Mode.[/info]\n")
                break

            # Process user input as a natural language command!
            with Progress(
                SpinnerColumn(),
                TextColumn("[progress.description]{task.description}"),
                transient=True
            ) as progress:
                progress.add_task(description="Spidey thinking...", total=None)
                parsed_action = ai.parse_command(user_speech)

            # Executing action
            action = parsed_action.get("action")
            params = parsed_action.get("params", {})

            if action == "chat":
                # General chat
                message = params.get("message")
                with Progress(
                    SpinnerColumn(),
                    TextColumn("[progress.description]{task.description}"),
                    transient=True
                ) as progress:
                    progress.add_task(description="Web-slinging thoughts to Gemini...", total=None)
                    response_text = ai.send_chat_message(message)
                
                console.print(Panel(
                    Markdown(response_text),
                    title="🕷️ Spidey-CLI Response 🕸️",
                    border_style="red" if config.get("spider_mode") else "blue"
                ))
                speak(response_text)
            else:
                # Other command, just dispatch it silently without voice announcements
                dispatcher.dispatch(parsed_action)

        except (KeyboardInterrupt, EOFError):
            speak("Goodbye!")
            console.print("\n[info]Exited Voice Mode. Back to Command Mode.[/info]\n")
            break
        except Exception as e:
            console.print(f"[error]Error in voice loop: {e}[/error]")
            speak("An unexpected error occurred in voice mode.")


# ==========================================
# 7. INTERACTIVE SHELL LOOP
# ==========================================
def start_interactive_shell(config, notes, searcher, weather, ai, dispatcher):
    """Starts the terminal shell loop with customized interactive commands."""
    
    # Custom ASCII Banner
    banner = """
[bold red]  🕸️  ================================================  🕸️[/bold red]
[bold red]    🕷️   SPIDEY AI CLI ASSISTANT - TERMINAL SHELL   🕷️[/bold red]
[bold red]  🕸️  ================================================  🕸️[/bold red]
    [cyan]Features:[/cyan] Natural Language Actions, File Search, Weather Lookup, Notes DB, AI Chat.
    
    [bold yellow]Useful Commands:[/bold yellow]
    [green]/search <pattern>[/green]      - Search files
    [green]/weather <city>[/green]        - Check weather forecast
    [green]/notes list[/green]            - Show all notes
    [green]/notes add[/green]             - Add a new note
    [green]/notes view <id>[/green]       - View note details
    [green]/notes delete <id>[/green]     - Remove note
    [green]/chat[/green]                  - Enter conversational AI chat loop
    [green]/voice[/green]                 - Enter hands-free voice loop (say requests!)
    [green]/config show[/green]           - View current settings
    [green]/config set <k> <v>[/green]     - Update settings (e.g. gemini_api_key)
    [green]/help[/green]                  - Show help menu
    [green]exit[/green] or [green]/exit[/green]           - Quit program

    [dim cyan]Or simply type your request in plain English! (e.g., 'what is the weather in Tokyo?')[/dim cyan]
    """
    console.print(banner)

    # Initialize chat session if API key is active
    if ai.has_api():
        ai.start_chat()
        console.print("[success]✓ Gemini AI Engine initialized and ready.[/success]\n")
    else:
        console.print("[warning]! No Gemini API Key found. CLI is running in OFFLINE mode.[/warning]")
        console.print("[info]  Run '/config set gemini_api_key <YOUR_KEY>' to unlock AI actions and chat.[/info]\n")

    chat_mode = False

    while True:
        try:
            # Dynamically set shell prompt
            if chat_mode:
                prompt_text = "💬 [bold red]Spidey-Chat[/bold red] [white]>[/white] "
            else:
                prompt_text = "🕸️  [bold red]Spidey-CLI[/bold red] [white]>[/white] "

            user_input = console.input(prompt_text).strip()
            if not user_input:
                continue

            # Check for exits
            if user_input.lower() in ["exit", "quit", "/exit", "/quit"]:
                if chat_mode:
                    chat_mode = False
                    console.print("[info]Exited AI Chat Mode. Back to Command Mode.[/info]\n")
                    continue
                else:
                    console.print("[bold red]Excelsior! Leaving CLI...[/bold red]")
                    break

            # Help shortcut
            if user_input.lower() in ["/help", "help", "?"]:
                console.print("""
    [bold yellow]Interactive CLI Shortcuts:[/bold yellow]
    - `/search <pattern> [directory]`
    - `/weather <city>`
    - `/notes list [optional query]`
    - `/notes add` (starts input form)
    - `/notes view <id>`
    - `/notes delete <id>`
    - `/chat` (enters dedicated chat room)
    - `/voice` (enters hands-free voice loop)
    - `/config show`
    - `/config set <key> <value>`
    - `exit` (leaves CLI or exits chat mode)
                """)
                continue

            # Dedicated Chat Mode loop
            if chat_mode:
                # Process single chat input
                with Progress(
                    SpinnerColumn(),
                    TextColumn("[progress.description]{task.description}"),
                    transient=True
                ) as progress:
                    progress.add_task(description="Slinging thoughts to Gemini...", total=None)
                    response_text = ai.send_chat_message(user_input)
                
                console.print(Panel(
                    Markdown(response_text),
                    title="🕷️ Spidey-CLI Response 🕸️",
                    border_style="red" if config.get("spider_mode") else "blue"
                ))
                speak_if_enabled(config, response_text)
                continue

            # Switch to Chat Mode command
            if user_input.lower() == "/chat":
                chat_mode = True
                console.print("[bold cyan]💬 ENTERED CONTINUOUS AI CHAT MODE[/bold cyan]")
                console.print("[dim cyan]Ask questions, write code, or just talk. Type 'exit' to return to CLI.[/dim cyan]\n")
                if not ai.has_api():
                    console.print("[warning]Running chat simulation (Offline). Provide an API Key to chat with Gemini.[/warning]")
                continue

            # Switch to Voice Mode command
            if user_input.lower() == "/voice":
                run_voice_loop(config, notes, searcher, weather, ai, dispatcher)
                continue

            # COMMAND SHORTCUT PARSING (Starts with '/')
            if user_input.startswith("/"):
                parts = user_input.split(maxsplit=2)
                cmd = parts[0].lower()
                arg_str = parts[1] if len(parts) > 1 else ""
                arg_extra = parts[2] if len(parts) > 2 else ""

                if cmd == "/search":
                    pattern = arg_str if arg_str else "*"
                    directory = arg_extra if arg_extra else "."
                    dispatcher.run_file_search(pattern, directory)
                
                elif cmd == "/weather":
                    city = f"{arg_str} {arg_extra}".strip()
                    if not city:
                        city = config.get("default_city")
                    dispatcher.run_weather_lookup(city)
                
                elif cmd == "/notes":
                    sub_parts = arg_str.split(maxsplit=1)
                    sub = sub_parts[0].lower() if sub_parts else "list"
                    sub_arg = sub_parts[1] if len(sub_parts) > 1 else ""
                    
                    if sub == "list":
                        dispatcher.run_notes_list(sub_arg or None)
                    elif sub == "add":
                        dispatcher.run_notes_add(None, None, None)
                    elif sub == "view":
                        try:
                            n_id = int(sub_arg) if sub_arg else None
                            dispatcher.run_notes_view(n_id)
                        except ValueError:
                            console.print("[error]Note ID must be an integer.[/error]")
                    elif sub == "delete":
                        try:
                            n_id = int(sub_arg) if sub_arg else None
                            dispatcher.run_notes_delete(n_id)
                        except ValueError:
                            console.print("[error]Note ID must be an integer.[/error]")
                    else:
                        console.print("[error]Unknown notes subcommand. Try list, add, view, delete.[/error]")

                elif cmd == "/config":
                    sub_parts = arg_str.split(maxsplit=1)
                    sub = sub_parts[0].lower() if sub_parts else "show"
                    
                    if sub == "show":
                        table = Table(title="Spidey-CLI Configurations", border_style="bold red")
                        table.add_column("Setting", style="cyan")
                        table.add_column("Value", style="yellow")
                        for k, v in config.config.items():
                            val = "********" if k == "gemini_api_key" and v else str(v)
                            table.add_row(k, val)
                        console.print(table)
                    
                    elif sub == "set":
                        if not sub_parts or len(sub_parts) < 2 or " " not in sub_parts[1]:
                            console.print("[error]Usage: /config set <key> <value>[/error]")
                            continue
                        k, v = sub_parts[1].split(maxsplit=1)
                        if k in config.config:
                            # Convert boolean values
                            if v.lower() == "true":
                                v = True
                            elif v.lower() == "false":
                                v = False
                            config.set(k, v)
                            console.print(f"[success]✓ Config setting '{k}' updated.[/success]")
                            # Re-init AI engine if key or model is set
                            if k == "gemini_api_key" or k == "gemini_model":
                                ai.__init__(
                                    api_key=config.get("gemini_api_key"),
                                    spider_mode=config.get("spider_mode"),
                                    model=config.get("gemini_model", "gemini-2.5-flash"),
                                    config_manager=config
                                )
                                if ai.has_api():
                                    ai.start_chat()
                                    console.print(f"[success]✓ Gemini AI Client restarted with model '{ai.model}'.[/success]")
                        else:
                            console.print(f"[error]Unknown config key '{k}'.[/error]")
                    else:
                        console.print("[error]Unknown config subcommand. Try 'show' or 'set'.[/error]")
                else:
                    console.print(f"[error]Unknown command: {cmd}. Type /help for assistance.[/error]")
                continue

            # NATURAL LANGUAGE PROCESSING (No leading '/')
            with Progress(
                SpinnerColumn(),
                TextColumn("[progress.description]{task.description}"),
                transient=True
            ) as progress:
                progress.add_task(description="Slinging web-lines to parse query...", total=None)
                parsed_action = ai.parse_command(user_input)

            # Debug logs if in offline fallback
            if not ai.has_api():
                console.print(f"[info](Offline Parser matched: [bold yellow]{parsed_action.get('action')}[/bold yellow])[/info]")
            
            # Execute Action
            dispatcher.dispatch(parsed_action)
            console.print("") # spacing

        except (KeyboardInterrupt, EOFError):
            console.print("\n[bold red]Excelsior! Leaving CLI...[/bold red]")
            break
        except Exception as e:
            console.print(f"[error]An unexpected error occurred in shell: {e}[/error]")


# ==========================================
# 8. SUBCOMMAND / ARGPARSE PARSING
# ==========================================
class CustomArgumentParser(argparse.ArgumentParser):
    """Custom parser that raises an exception instead of exiting on error."""
    def error(self, message):
        raise argparse.ArgumentError(None, message)


# ==========================================
# 8. SUBCOMMAND / ARGPARSE PARSING
# ==========================================
def parse_arguments_and_run(config, notes, searcher, weather, ai, dispatcher):
    """Command-line argument router when running directly from terminal."""
    # Intercept voice loop subcommand directly
    if len(sys.argv) > 1 and sys.argv[1].lower() in ["voice", "/voice"]:
        run_voice_loop(config, notes, searcher, weather, ai, dispatcher)
        return

    parser = CustomArgumentParser(
        description="Spidey-CLI: AI-powered developer CLI command assistant.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python spiderman_terminal.py search "*.py" --dir ./src
  python spiderman_terminal.py weather Paris
  python spiderman_terminal.py notes list python
  python spiderman_terminal.py notes add "Ideas" "A new coding task"
  python spiderman_terminal.py chat "How do web-sockets work?"
  python spiderman_terminal.py "find files matching *.json in this folder" (NL command)
"""
    )
    
    subparsers = parser.add_subparsers(dest="command", help="Subcommand to run")

    # Search Subcommand
    search_p = subparsers.add_parser("search", help="Search files in path")
    search_p.add_argument("pattern", nargs="?", default="*", help="File pattern matching glob (e.g. *.py)")
    search_p.add_argument("--dir", default=".", help="Root directory search path")
    search_p.add_argument("--content", default=None, help="Text query to search inside files")

    # Weather Subcommand
    weather_p = subparsers.add_parser("weather", help="Lookup weather forecast")
    weather_p.add_argument("city", nargs="?", help="City name for lookup")

    # Notes Subcommand
    notes_p = subparsers.add_parser("notes", help="CRUD notes operations")
    notes_sub = notes_p.add_subparsers(dest="action", help="Notes subcommands")
    
    notes_list_p = notes_sub.add_parser("list", help="List notes")
    notes_list_p.add_argument("query", nargs="?", default=None, help="Search term filter")
    
    notes_add_p = notes_sub.add_parser("add", help="Add note")
    notes_add_p.add_argument("title", help="Note title")
    notes_add_p.add_argument("content", help="Note text body")
    notes_add_p.add_argument("--tags", default="", help="Comma separated tags")
    
    notes_view_p = notes_sub.add_parser("view", help="View note content")
    notes_view_p.add_argument("id", type=int, help="ID of note to view")
    
    notes_del_p = notes_sub.add_parser("delete", help="Delete note")
    notes_del_p.add_argument("id", type=int, help="ID of note to delete")

    # Chat Subcommand
    chat_p = subparsers.add_parser("chat", help="Chat with AI")
    chat_p.add_argument("message", nargs="?", default=None, help="Question / statement to prompt AI")

    # Config Subcommand
    config_p = subparsers.add_parser("config", help="Manage configuration settings")
    config_sub = config_p.add_subparsers(dest="action", help="Config operations")
    config_sub.add_parser("show", help="Show configurations")
    config_set_p = config_sub.add_parser("set", help="Set configuration value")
    config_set_p.add_argument("key", help="Configuration key (e.g. gemini_api_key)")
    config_set_p.add_argument("value", help="Value to set")

    # Shell Subcommand
    subparsers.add_parser("shell", help="Run interactive terminal loop")

    # Parse arguments
    try:
        # If the user specifically asks for help, let the standard parser display it
        if "-h" in sys.argv or "--help" in sys.argv:
            # We use standard argparse to print help and exit
            argparse.ArgumentParser.parse_args(parser)
            return

        args = parser.parse_args()
    except (argparse.ArgumentError, TypeError, ValueError):
        # Fallback to natural language processing!
        query = " ".join(sys.argv[1:])
        
        # Display progress spinner
        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            transient=True
        ) as progress:
            progress.add_task(description="Parsing natural language query...", total=None)
            parsed_action = ai.parse_command(query)
            
        if not ai.has_api():
            console.print(f"[info](Offline Parser matched: [bold yellow]{parsed_action.get('action')}[/bold yellow])[/info]")
        
        dispatcher.dispatch(parsed_action)
        return

    if not args.command or args.command == "shell":
        start_interactive_shell(config, notes, searcher, weather, ai, dispatcher)
        return


    # Dispatch normal subcommands
    if args.command in ["search", "find"]:
        dispatcher.run_file_search(args.pattern, args.dir)
        
    elif args.command == "weather":
        city = args.city or config.get("default_city")
        dispatcher.run_weather_lookup(city)
        
    elif args.command == "notes":
        if not args.action or args.action == "list":
            dispatcher.run_notes_list(getattr(args, "query", None))
        elif args.action == "add":
            dispatcher.run_notes_add(args.title, args.content, args.tags)
        elif args.action == "view":
            dispatcher.run_notes_view(args.id)
        elif args.action == "delete":
            dispatcher.run_notes_delete(args.id)
            
    elif args.command == "chat":
        if args.message:
            dispatcher.run_chat_one_off(args.message)
        else:
            # Entered interactive chat loop
            start_interactive_shell(config, notes, searcher, weather, ai, dispatcher)
            
    elif args.command == "config":
        if not args.action or args.action == "show":
            for k, v in config.config.items():
                val = "********" if k == "gemini_api_key" and v else str(v)
                console.print(f"[cyan]{k}:[/cyan] [yellow]{val}[/yellow]")
        elif args.action == "set":
            if args.key in config.config:
                v = args.value
                if v.lower() == "true":
                    v = True
                elif v.lower() == "false":
                    v = False
                config.set(args.key, v)
                console.print(f"[success]✓ Config setting '{args.key}' set to '{args.value}'.[/success]")
            else:
                console.print(f"[error]Unknown config setting key '{args.key}'.[/error]")


# ==========================================
# MAIN ENTRY POINT
# ==========================================
def main():
    config = ConfigManager()
    notes = NotesManager()
    searcher = FileSearcher()
    weather = WeatherClient()
    
    # Initialize AI client wrapper
    key = config.get("gemini_api_key")
    spider_mode = config.get("spider_mode")
    model = config.get("gemini_model", "gemini-2.5-flash")
    ai = AIEngine(api_key=key, spider_mode=spider_mode, model=model, config_manager=config)
    
    dispatcher = CommandDispatcher(config, notes, searcher, weather, ai)
    
    parse_arguments_and_run(config, notes, searcher, weather, ai, dispatcher)

if __name__ == "__main__":
    main()

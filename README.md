# 🕷️ Spidey-CLI: Spider-Man Themed AI Terminal Assistant 🕸️

Spidey-CLI is a powerful, interactive, command-line AI assistant infused with the witty, developer-friendly persona of Spider-Man. It serves as a personal developer companion that can run chat sessions, handle voice-based hands-free commands, search files, check weather, keep SQLite notes, and talk back to you in multiple languages.

---

## 🚀 Tech Stack

![Python](https://img.shields.io/badge/Python-3776AB?style=for-the-badge&logo=python&logoColor=white)
![Google Gemini](https://img.shields.io/badge/Gemini-8E75C2?style=for-the-badge&logo=googlegemini&logoColor=white)
![Pygame](https://img.shields.io/badge/Pygame-F25F5C?style=for-the-badge&logo=python&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-07405E?style=for-the-badge&logo=sqlite&logoColor=white)
![Markdown](https://img.shields.io/badge/Markdown-000000?style=for-the-badge&logo=markdown&logoColor=white)

---

## ✨ Key Features

1. **Spider-Man AI Persona**: Powered by the Gemini API, Spidey-CLI acts as a brilliant, joke-cracking sidekick who helps you solve bugs, format code, and keep you entertained.
2. **Multilingual Speech Synthesis**:
   - **Odia (Oriya) Support**: Bypasses the standard limits of Google Translate TTS by programmatically transliterating Odia script to Devanagari and outputting voice via a phonetic Hindi voice.
   - **Hindi Support**: Seamless native Devanagari speech.
   - **English Support**: Dynamic, clear spoken English.
   - **Adaptive Fallback**: Intelligently detects the content type (e.g., falls back to English TTS for API error messages, preventing silence or garbled readings).
3. **Background Speech Pipelining**: Splitting text into sentences and queuing them asynchronously using a threaded speech player. Plays the first sentence in **<0.5 seconds** while generating subsequent parts in the background.
4. **Hands-free Voice Mode (`/voice`)**: Allows you to execute commands and chat purely by speaking.
5. **SQLite Note Keeping**: Local database supporting adding, viewing, listing, searching, and deleting notes with tags.
6. **File Searching & Crawling**: Fast crawler to find matching patterns in directories.
7. **Weather Checker**: Quick updates for any city using wttr.in.
8. **Interactive CLI Configuration**: Customize the model, default city, voice language, and speech output mode on the fly.

---

## 🛠️ Installation

### 1. Prerequisites
Ensure you have **Python 3.10+** installed. Install the required external packages:

```powershell
pip install requests pygame gtts sounddevice soundfile speechrecognition pyttsx3 rich google-genai
```

> [!NOTE]
> *On Windows, `winsound` is used for voice loops and requires no extra installation.*

### 2. Get a Gemini API Key
Get a free API key from Google AI Studio.

---

## ⚙️ Configuration

Start the application by running:
```powershell
python spiderman_terminal.py
```

Inside the CLI, configure your settings:

```text
# Enable or disable vocal responses
/config set voice_enabled true

# Configure speech language (English)
/config set voice_language en-US

# Configure speech language for Hindi
/config set voice_language hi-IN

# Configure speech language for Odia (Oriya)
/config set voice_language or-IN

# Check current configuration details
/config list
```

---

## 📖 How to Run

### 💬 1. Interactive CLI Mode
Launches the terminal where you can chat or execute command commands.
```powershell
python spiderman_terminal.py
```

### 🎙️ 2. Hands-Free Voice Mode
Automatically starts recording and listening. Speak your query and Spidey-CLI will speak the answer back.
```powershell
python spiderman_terminal.py /voice
```

### 🤖 3. Dedicated Chat Mode
Bypasses action dispatcher and acts as a direct chat assistant.
```powershell
python spiderman_terminal.py /chat
```

---

## ⌨️ Command Guide

You can run these command strings in the interactive CLI:

| Command | Action |
| :--- | :--- |
| `/chat` | Enter dedicated chat-only loop. |
| `/voice` | Activate hands-free voice control. |
| `/weather [City]` | View current weather of the selected city. |
| `/notes add` | Start interactive note adding prompt. |
| `/notes list` | List all saved SQLite notes. |
| `/notes view [ID]` | Read a note by its ID. |
| `/notes delete [ID]` | Remove a note. |
| `/find [Pattern] [Dir]` | Search files matching pattern inside directory. |
| `/config list` | Show current key-values in settings. |
| `/config set [Key] [Val]`| Update a setting (e.g. `voice_language`, `gemini_model`). |
| `/clear` | Clear the console output. |
| `/exit` | Exit the CLI. |

---

## 🔊 How the Speech System Works

```mermaid
graph TD
    A[Gemini Response Received] --> B{Contains Odia Script?}
    B -- Yes --> C[Filter out English Transliterations]
    C --> D[Transliterate Odia to Devanagari]
    D --> E[Synthesize using Hindi TTS Voice]
    B -- No --> F{Contains Devanagari?}
    F -- Yes --> G[Filter out English Transliterations]
    G --> H[Synthesize using Hindi TTS Voice]
    F -- No --> I[Synthesize using English TTS Voice]
    E --> J[Split into Sentences]
    H --> J
    I --> J
    J --> K[Enqueue Sentences to Background Thread]
    K --> L[Synthesize & Play First Chunk instantly]
    L --> M[Preempt / Cancel active speech if new response starts]
```

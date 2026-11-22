const LANGUAGE_OPTIONS = [
  ["hi-IN", "हिंदी / Hinglish"],
  ["en-IN", "English (India)"],
  ["ar-AE", "العربية"]
];
const FEMALE_VOICE_HINTS = [
  "swara", "neerja", "kalpana", "heera", "zira", "hindi", "google हिन्दी",
  "female", "aria", "jenny"
];
const DEFAULT_LANGUAGE = "hi-IN";
const HANDSFREE_KEY = "parth.voice.handsFree";
const SPEECH_COOLDOWN_MS = 1200;

function readStorage(storage, key) {
  try { return storage.getItem(key); } catch { return null; }
}

function writeStorage(storage, key, value) {
  try { storage.setItem(key, value); } catch { /* Voice controls remain usable without storage. */ }
}

function voicesForLanguage(voices, selectedLanguage) {
  const language = selectedLanguage.toLowerCase();
  if (language === "ar-ae") {
    return voices.filter(voice => voice.lang.toLowerCase().startsWith("ar"));
  }
  const exact = voices.filter(voice => voice.lang.toLowerCase() === language);
  if (exact.length) return exact;
  const family = language.split("-")[0];
  return voices.filter(voice => voice.lang.toLowerCase().startsWith(`${family}-`) || voice.lang.toLowerCase() === family);
}

function preferredVoice(voices) {
  for (const hint of FEMALE_VOICE_HINTS) {
    const match = voices.find(voice => voice.name.toLocaleLowerCase().includes(hint.toLocaleLowerCase()));
    if (match) return match;
  }
  return voices[0] || null;
}

function normalizeTranscript(text) {
  return String(text || "")
    .normalize("NFKD")
    .replace(/[\u064B-\u065F\u0670\u06D6-\u06ED\p{M}]/gu, "")
    .toLocaleLowerCase()
    .replace(/[^\p{L}\p{N}\s]/gu, " ")
    .replace(/\s+/g, " ")
    .trim();
}

function hasThreeWordRun(left, right) {
  for (let index = 0; index <= left.length - 3; index += 1) {
    for (let otherIndex = 0; otherIndex <= right.length - 3; otherIndex += 1) {
      if (left[index] === right[otherIndex]
        && left[index + 1] === right[otherIndex + 1]
        && left[index + 2] === right[otherIndex + 2]) return true;
    }
  }
  return false;
}

function isEcho(transcript, replies) {
  const normalized = normalizeTranscript(transcript);
  if (!normalized) return false;
  const words = normalized.split(" ");
  const tokens = new Set(words);
  return replies.some(reply => {
    if (!reply) return false;
    if (reply.includes(normalized)) return true;
    const replyWords = reply.split(" ");
    if (hasThreeWordRun(words, replyWords)) return true;
    const replyTokens = new Set(replyWords);
    let shared = 0;
    for (const token of tokens) if (replyTokens.has(token)) shared += 1;
    const union = tokens.size + replyTokens.size - shared;
    return union > 0 && shared / union > 0.5;
  });
}

function speechChunks(text) {
  const sentences = String(text || "").match(/[^.!?।؟]+[.!?।؟]?/gu) || [];
  const chunks = [];
  let length = 0;
  for (const rawSentence of sentences) {
    if (chunks.length === 2 || length >= 220) break;
    const sentence = rawSentence.trim();
    if (!sentence) continue;
    const available = 220 - length;
    const chunk = Array.from(sentence).slice(0, available).join("").trimEnd();
    if (chunk) {
      chunks.push(chunk);
      length += Array.from(chunk).length;
    }
    if (chunk.length < sentence.length) break;
  }
  return chunks;
}

class ParthVoiceController {
  constructor() {
    const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    this.recognition = Recognition ? new Recognition() : null;
    if (this.recognition) {
      this.recognition.continuous = true;
      this.recognition.interimResults = true;
    }
    this.synthesis = window.speechSynthesis || null;
    this.state = "idle";
    this.language = DEFAULT_LANGUAGE;
    this.handsFree = false;
    this.manualListening = false;
    this.recognitionStarting = false;
    this.recognitionActive = false;
    this.recognitionStartedAt = 0;
    this.abortWaiters = [];
    this.restartTimer = 0;
    this.stateTimer = 0;
    this.watchdogTimer = 0;
    this.speechVersion = 0;
    this.speechJobPending = false;
    this.speaking = false;
    this.speechEndedAt = 0;
    this.recentReplies = [];
    this.echoDropTimes = [];
    this.lastDroppedTranscript = "";
    this.lastEchoNoticeAt = 0;
    this.mute = false;
    this.elements = null;
    this.onText = () => {};
    this.setUiState = () => {};
    this.onNotice = () => {};
    this.uiCleanups = [];
    this.availableVoices = [];
    this.matchingVoices = [];
    this.selectedVoice = null;
    this.voiceRetryCount = 0;
    this.voiceRetryTimer = 0;
    this.micPressed = false;
    this.bindRecognition();
  }

  listen(target, eventName, handler) {
    target.addEventListener(eventName, handler);
    this.uiCleanups.push(() => target.removeEventListener(eventName, handler));
  }

  bindRecognition() {
    if (!this.recognition) return;
    this.recognition.onstart = () => {
      this.recognitionStarting = false;
      this.recognitionActive = true;
      this.recognitionStartedAt = Date.now();
      if (this.state !== "listening" || !this.voiceInputEnabled()) {
        this.abortRecognition();
        return;
      }
      this.setMicStatus("Listening...");
    };
    this.recognition.onresult = event => this.handleResult(event);
    this.recognition.onerror = event => this.handleRecognitionError(event);
    this.recognition.onend = () => this.handleRecognitionEnd();
  }

  rebind(elements, onText, setUiState, onNotice) {
    if (this.elements) this.detach();
    this.elements = elements;
    this.onText = onText;
    this.setUiState = setUiState;
    this.onNotice = onNotice || (() => {});
    this.handsFree = false;
    this.manualListening = false;
    this.language = readStorage(sessionStorage, "parth.voice.language") || DEFAULT_LANGUAGE;
    if (!LANGUAGE_OPTIONS.some(([code]) => code === this.language)) this.language = DEFAULT_LANGUAGE;
    writeStorage(sessionStorage, HANDSFREE_KEY, "false");
    this.mute = false;
    this.speechJobPending = false;
    this.speaking = false;
    this.state = "idle";

    elements.language.replaceChildren(...LANGUAGE_OPTIONS.map(([value, label]) => {
      const option = document.createElement("option");
      option.value = value;
      option.textContent = label;
      return option;
    }));
    elements.language.value = this.language;
    elements.handsFree.setAttribute("aria-pressed", "false");
    elements.handsFree.classList.remove("is-active");
    elements.handsFree.textContent = "Hold to talk";
    elements.voiceStatus.textContent = this.recognition
      ? "Mic ready"
      : "Mic blocked: speech recognition is unavailable in this browser.";
    elements.debugState.textContent = this.state;
    elements.debugDropped.textContent = "None";
    if (!this.recognition) {
      elements.handsFree.disabled = true;
      elements.mic.disabled = true;
    }
    if (!this.synthesis) {
      elements.voiceSelect.disabled = true;
      elements.testVoice.disabled = true;
    }

    const startingRate = Number(readStorage(localStorage, "parth.voice.rate") || 1);
    elements.rate.value = String(Math.min(1.2, Math.max(0.8, startingRate)));
    elements.rateValue.textContent = `${Number(elements.rate.value).toFixed(1)}x`;
    elements.panel.dir = this.language === "ar-AE" ? "rtl" : "ltr";

    this.listen(elements.language, "change", () => {
      this.language = LANGUAGE_OPTIONS.some(([code]) => code === elements.language.value)
        ? elements.language.value
        : DEFAULT_LANGUAGE;
      writeStorage(sessionStorage, "parth.voice.language", this.language);
      if (this.recognition) this.recognition.lang = this.language;
      elements.panel.dir = this.language === "ar-AE" ? "rtl" : "ltr";
      this.fillVoiceChoices();
    });
    this.listen(elements.voiceSelect, "change", () => {
      this.selectedVoice = this.matchingVoices.find(voice => voice.name === elements.voiceSelect.value) || null;
      if (this.selectedVoice) writeStorage(localStorage, this.voicePreferenceKey(), this.selectedVoice.name);
    });
    this.listen(elements.testVoice, "click", () => {
      const samples = {
        "hi-IN": "नमस्ते, मैं पार्थ हूँ।",
        "en-IN": "Hello, I am Parth.",
        "ar-AE": "مرحبا، أنا بارث."
      };
      this.speak(samples[this.language] || samples["hi-IN"]);
    });
    this.listen(elements.rate, "input", () => {
      const value = Math.min(1.2, Math.max(0.8, Number(elements.rate.value) || 1));
      elements.rateValue.textContent = `${value.toFixed(1)}x`;
      writeStorage(localStorage, "parth.voice.rate", String(value));
    });
    this.listen(elements.handsFree, "click", () => this.setHandsFree(!this.handsFree));
    this.listen(elements.mic, "pointerdown", event => {
      if (event.button !== 0 || this.handsFree || this.state === "speaking" || this.speechJobPending) return;
      event.preventDefault();
      this.micPressed = true;
      elements.mic.setPointerCapture?.(event.pointerId);
      this.startListening(true);
    });
    const releaseMic = () => {
      if (!this.micPressed) return;
      this.micPressed = false;
      this.stopListening();
    };
    this.listen(elements.mic, "pointerup", releaseMic);
    this.listen(elements.mic, "pointercancel", releaseMic);
    this.listen(elements.mic, "lostpointercapture", releaseMic);
    this.listen(elements.mic, "click", event => {
      if (event.detail !== 0) return;
      if (this.state === "speaking" || this.speechJobPending) this.interrupt();
      else if (this.state === "listening") this.stopListening();
      else this.startListening(true);
    });
    this.listen(elements.mute, "click", () => {
      this.mute = !this.mute;
      elements.mute.setAttribute("aria-pressed", String(this.mute));
      elements.mute.textContent = this.mute ? "Unmute voice" : "Mute voice";
      if (this.mute) this.interrupt();
    });
    this.listen(elements.debugToggle, "click", () => {
      const expanded = elements.debugToggle.getAttribute("aria-expanded") !== "true";
      elements.debugToggle.setAttribute("aria-expanded", String(expanded));
      elements.debugPanel.hidden = !expanded;
    });

    if (this.synthesis) {
      this.fillVoiceChoices();
      if (typeof this.synthesis.addEventListener === "function") {
        const changed = () => this.fillVoiceChoices();
        this.synthesis.addEventListener("voiceschanged", changed);
        this.uiCleanups.push(() => this.synthesis.removeEventListener("voiceschanged", changed));
      } else {
        const previousHandler = this.synthesis.onvoiceschanged;
        const handler = event => {
          if (typeof previousHandler === "function") previousHandler.call(this.synthesis, event);
          this.fillVoiceChoices();
        };
        this.synthesis.onvoiceschanged = handler;
        this.uiCleanups.push(() => {
          if (this.synthesis.onvoiceschanged === handler) this.synthesis.onvoiceschanged = previousHandler;
        });
      }
    }
    if (this.recognition) this.recognition.lang = this.language;
    this.updateDebug();
  }

  detach() {
    this.handsFree = false;
    this.manualListening = false;
    writeStorage(sessionStorage, HANDSFREE_KEY, "false");
    this.clearTimers();
    this.speechVersion += 1;
    const hadSpeech = this.speechJobPending || this.speaking;
    this.speechJobPending = false;
    this.speaking = false;
    if (hadSpeech) this.synthesis?.cancel();
    if (this.state !== "idle") this.transition("idle");
    this.abortRecognition();
    for (const cleanup of this.uiCleanups.splice(0)) cleanup();
    this.elements = null;
    this.onText = () => {};
    this.setUiState = () => {};
    this.onNotice = () => {};
  }

  fillVoiceChoices() {
    if (!this.synthesis || !this.elements) return;
    const voices = this.synthesis.getVoices();
    if (!voices.length) {
      if (this.voiceRetryCount < 12 && !this.voiceRetryTimer) {
        this.voiceRetryCount += 1;
        this.voiceRetryTimer = window.setTimeout(() => {
          this.voiceRetryTimer = 0;
          this.fillVoiceChoices();
        }, 250);
      }
      return;
    }
    this.availableVoices = voices;
    this.voiceRetryCount = 0;
    clearTimeout(this.voiceRetryTimer);
    this.voiceRetryTimer = 0;
    this.matchingVoices = voicesForLanguage(voices, this.language);
    this.elements.voiceSelect.replaceChildren();
    if (!this.matchingVoices.length) {
      const option = document.createElement("option");
      option.value = "";
      option.textContent = "System default (no matching voice found)";
      this.elements.voiceSelect.append(option);
      this.selectedVoice = null;
      return;
    }
    const savedName = readStorage(localStorage, this.voicePreferenceKey());
    this.selectedVoice = this.matchingVoices.find(voice => voice.name === savedName) || preferredVoice(this.matchingVoices);
    this.matchingVoices.forEach(voice => {
      const option = document.createElement("option");
      option.value = voice.name;
      option.textContent = `${voice.name} (${voice.lang})`;
      this.elements.voiceSelect.append(option);
    });
    this.elements.voiceSelect.value = this.selectedVoice?.name || this.matchingVoices[0].name;
    if (this.selectedVoice) writeStorage(localStorage, this.voicePreferenceKey(), this.selectedVoice.name);
  }

  voicePreferenceKey() {
    return `parth.voice.choice.${this.language}`;
  }

  voiceInputEnabled() {
    return this.handsFree || this.manualListening;
  }

  updateHandsFreeButton() {
    if (!this.elements) return;
    this.elements.handsFree.setAttribute("aria-pressed", String(this.handsFree));
    this.elements.handsFree.classList.toggle("is-active", this.handsFree);
    this.elements.handsFree.textContent = this.handsFree ? "Hands-free: On" : "Hold to talk";
  }

  setMicStatus(text) {
    if (this.elements) this.elements.voiceStatus.textContent = text;
  }

  updateDebug() {
    if (!this.elements) return;
    this.elements.debugState.textContent = this.state;
    this.elements.debugDropped.textContent = this.lastDroppedTranscript || "None";
  }

  transition(nextState) {
    if (this.state === nextState) return;
    const previous = this.state;
    this.state = nextState;
    console.debug(`[Parth voice ${new Date().toISOString()}] ${previous} -> ${nextState}`);
    this.updateDebug();
    this.setUiState(nextState);
  }

  handleResult(event) {
    if (this.state !== "listening" || !this.voiceInputEnabled()) return;
    const eventTimestamp = Number(event.timeStamp);
    const eventWallTime = Number.isFinite(eventTimestamp)
      ? (performance.timeOrigin || Date.now() - performance.now()) + eventTimestamp
      : Date.now();
    const speechGuardUntil = this.speechEndedAt + SPEECH_COOLDOWN_MS;
    if (Date.now() < speechGuardUntil
      || eventWallTime < speechGuardUntil
      || this.recognitionStartedAt < speechGuardUntil) return;

    const first = Math.max(0, Number(event.resultIndex) || 0);
    for (let index = first; index < event.results.length; index += 1) {
      const result = event.results[index];
      if (!result?.isFinal) continue;
      const transcript = result[0]?.transcript?.trim() || "";
      if (!transcript) continue;
      if (isEcho(transcript, this.recentReplies)) {
        this.recordEchoDrop(transcript);
        continue;
      }
      this.manualListening = false;
      this.transition("thinking");
      this.setMicStatus("Thinking...");
      this.abortRecognition();
      this.onText(transcript, "voice");
      return;
    }
  }

  recordEchoDrop(transcript) {
    const now = Date.now();
    this.lastDroppedTranscript = transcript.slice(0, 180);
    this.echoDropTimes = this.echoDropTimes.filter(timestamp => now - timestamp < 30000);
    this.echoDropTimes.push(now);
    this.updateDebug();
    if (this.echoDropTimes.length < 2) return;
    this.echoDropTimes = [];
    this.setHandsFree(false);
    if (now - this.lastEchoNoticeAt >= 30000) {
      this.lastEchoNoticeAt = now;
      this.onNotice("Echo detected. Use earphones or hold the Mic button to talk.");
    }
  }

  handleRecognitionError(event) {
    const error = event.error || "unknown error";
    if (error === "aborted") return;
    if (error === "no-speech") {
      this.setMicStatus("Mic ready");
      return;
    }
    let status;
    if (error === "audio-capture") {
      status = "Mic busy: close other apps/tabs using the microphone";
    } else if (error === "not-allowed" || error === "service-not-allowed") {
      status = "Mic blocked: click the lock/site-controls icon beside the address bar → Site settings → Microphone → Allow, then reload. On Windows, also enable Settings → Privacy & security → Microphone and microphone access for desktop apps.";
    } else if (error === "device-not-found") {
      status = "Mic blocked: connect or enable a microphone in system sound settings, then press Mic again.";
    } else {
      status = `Mic blocked: speech recognition failed (${error}). Check microphone permissions, then reload.`;
    }
    this.handsFree = false;
    this.manualListening = false;
    writeStorage(sessionStorage, HANDSFREE_KEY, "false");
    this.updateHandsFreeButton();
    if (this.state === "listening") this.transition("idle");
    this.setMicStatus(status);
  }

  handleRecognitionEnd() {
    this.recognitionStarting = false;
    this.recognitionActive = false;
    for (const resolve of this.abortWaiters.splice(0)) resolve();
    if (this.state === "listening" && this.handsFree) {
      clearTimeout(this.restartTimer);
      this.restartTimer = window.setTimeout(() => {
        this.restartTimer = 0;
        if (this.state === "listening" && this.handsFree && !this.recognitionActive) {
          this.beginRecognition();
        }
      }, 350);
    } else if (this.state === "listening") {
      this.manualListening = false;
      this.transition("idle");
      this.setMicStatus("Mic ready");
    }
  }

  beginRecognition() {
    if (!this.recognition || this.recognitionActive || this.recognitionStarting
      || this.state !== "listening" || !this.voiceInputEnabled()) return false;
    clearTimeout(this.restartTimer);
    this.restartTimer = 0;
    this.recognitionStarting = true;
    this.recognitionActive = true;
    this.recognitionStartedAt = Date.now();
    try {
      this.recognition.lang = this.language;
      this.recognition.start();
      return true;
    } catch (error) {
      this.recognitionStarting = false;
      this.recognitionActive = false;
      this.handleStartError(error);
      return false;
    }
  }

  handleStartError(error) {
    const name = error?.name || "";
    this.handsFree = false;
    this.manualListening = false;
    writeStorage(sessionStorage, HANDSFREE_KEY, "false");
    this.updateHandsFreeButton();
    if (this.state === "listening") this.transition("idle");
    if (name === "NotAllowedError" || name === "SecurityError") {
      this.setMicStatus("Mic blocked: click the lock/site-controls icon beside the address bar → Site settings → Microphone → Allow, then reload. On Windows, also enable Settings → Privacy & security → Microphone and microphone access for desktop apps.");
    } else if (name === "NotReadableError" || name === "AbortError" || name === "InvalidStateError") {
      this.setMicStatus("Mic busy: close other apps/tabs using the microphone");
    } else {
      this.setMicStatus(`Mic blocked: ${error?.message || "speech recognition could not start"}. Check microphone permissions and reload.`);
    }
  }

  abortRecognition() {
    clearTimeout(this.restartTimer);
    this.restartTimer = 0;
    if (!this.recognition || (!this.recognitionActive && !this.recognitionStarting)) return;
    try {
      this.recognition.abort();
    } catch {
      this.recognitionStarting = false;
      this.recognitionActive = false;
      for (const resolve of this.abortWaiters.splice(0)) resolve();
    }
  }

  abortRecognitionAndWait() {
    if (!this.recognition) return Promise.resolve();
    if (!this.recognitionActive && !this.recognitionStarting) {
      try { this.recognition.abort(); } catch { /* No recognition session is active. */ }
      return Promise.resolve();
    }
    clearTimeout(this.restartTimer);
    this.restartTimer = 0;
    return new Promise(resolve => {
      let done = false;
      const finish = () => {
        if (done) return;
        done = true;
        clearTimeout(timeout);
        this.abortWaiters = this.abortWaiters.filter(waiter => waiter !== finish);
        resolve();
      };
      const timeout = window.setTimeout(() => {
        this.recognitionStarting = false;
        this.recognitionActive = false;
        finish();
      }, 500);
      this.abortWaiters.push(finish);
      try {
        this.recognition.abort();
      } catch {
        finish();
      }
    });
  }

  setHandsFree(enabled) {
    this.handsFree = Boolean(enabled) && Boolean(this.recognition);
    this.manualListening = false;
    writeStorage(sessionStorage, HANDSFREE_KEY, String(this.handsFree));
    this.updateHandsFreeButton();
    if (this.handsFree) {
      if (this.state === "idle") this.startListening(false);
    } else if (this.state === "listening") {
      this.transition("idle");
      this.abortRecognition();
      this.setMicStatus("Mic ready");
    }
  }

  startListening(manual = true, fromCooldown = false) {
    if (!this.recognition) {
      this.setMicStatus("Mic blocked: speech recognition is unavailable in this browser.");
      return false;
    }
    if (this.state !== "idle" && !(fromCooldown && this.state === "cooldown")) return false;
    if (!fromCooldown && (this.state === "speaking" || this.state === "thinking" || this.state === "cooldown")) return false;
    if (this.synthesis?.speaking || this.synthesis?.pending) return false;
    this.manualListening = Boolean(manual) && !this.handsFree;
    if (!this.handsFree && !this.manualListening) return false;
    this.transition("listening");
    this.setMicStatus("Mic ready");
    return this.beginRecognition();
  }

  stopListening() {
    if (this.state !== "listening") return;
    this.manualListening = false;
    this.transition("idle");
    this.abortRecognition();
    this.setMicStatus("Mic ready");
  }

  markThinking() {
    this.manualListening = false;
    if (this.state === "speaking" || this.state === "cooldown") this.cancelSpeech();
    if (this.state !== "thinking") this.transition("thinking");
    this.abortRecognition();
  }

  finishTurn() {
    if (this.state !== "thinking") return;
    this.transition("idle");
    if (this.handsFree) window.setTimeout(() => this.startListening(false), 0);
  }

  rememberReply(text) {
    const normalized = normalizeTranscript(text);
    if (!normalized) return;
    this.recentReplies.push(normalized);
    this.recentReplies = this.recentReplies.slice(-3);
  }

  speak(text) {
    const chunks = speechChunks(text);
    if (!chunks.length || this.mute || !this.synthesis || !window.SpeechSynthesisUtterance) {
      this.finishTurn();
      return;
    }
    if (this.speechJobPending || this.speaking || this.state === "cooldown") this.cancelSpeech();
    const version = ++this.speechVersion;
    this.speechJobPending = true;
    this.manualListening = false;
    if (this.state !== "thinking") this.transition("thinking");
    this.setMicStatus("Preparing voice...");
    this.currentReply = chunks.join(" ");
    void this.abortRecognitionAndWait().then(() => {
      if (version !== this.speechVersion || this.state !== "thinking") return;
      this.speechJobPending = false;
      this.speaking = true;
      this.transition("speaking");
      this.playChunk(chunks, 0, version);
    });
  }

  playChunk(chunks, index, version) {
    if (version !== this.speechVersion || index >= chunks.length) {
      this.waitForSynthesisIdle(version);
      return;
    }
    const utterance = new SpeechSynthesisUtterance(chunks[index]);
    utterance.lang = this.language;
    utterance.rate = Math.min(1.2, Math.max(0.8, Number(this.elements?.rate.value) || 1));
    utterance.pitch = 1.0;
    utterance.voice = this.selectedVoice;
    let completed = false;
    const finishChunk = timedOut => {
      if (completed || version !== this.speechVersion) return;
      completed = true;
      clearTimeout(this.watchdogTimer);
      this.watchdogTimer = 0;
      if (timedOut) {
        this.synthesis.cancel();
        this.waitForSynthesisIdle(version);
      } else if (index + 1 < chunks.length) {
        this.playChunk(chunks, index + 1, version);
      } else {
        this.waitForSynthesisIdle(version);
      }
    };
    utterance.onstart = () => {
      if (version === this.speechVersion) {
        if (index === 0) this.rememberReply(this.currentReply);
        this.setMicStatus("Speaking...");
      }
    };
    utterance.onend = () => finishChunk(false);
    utterance.onerror = () => finishChunk(true);
    try {
      this.synthesis.speak(utterance);
      this.watchdogTimer = window.setTimeout(
        () => finishChunk(true),
        Math.ceil(Array.from(chunks[index]).length / 12 * 1000) + 1500
      );
    } catch {
      finishChunk(true);
    }
  }

  waitForSynthesisIdle(version) {
    if (version !== this.speechVersion) return;
    if (!this.synthesis?.speaking && !this.synthesis?.pending) {
      this.finishSpeech(version);
      return;
    }
    this.stateTimer = window.setTimeout(() => this.waitForSynthesisIdle(version), 100);
  }

  finishSpeech(version) {
    if (version !== this.speechVersion || this.state !== "speaking") return;
    clearTimeout(this.watchdogTimer);
    this.watchdogTimer = 0;
    this.speaking = false;
    this.speechJobPending = false;
    this.speechEndedAt = Date.now();
    this.transition("cooldown");
    this.setMicStatus("Mic ready");
    this.waitForCooldown(version);
  }

  waitForCooldown(version) {
    if (version !== this.speechVersion || this.state !== "cooldown") return;
    const cooled = Date.now() - this.speechEndedAt >= SPEECH_COOLDOWN_MS;
    if (cooled && !this.synthesis?.speaking && !this.synthesis?.pending) {
      if (this.handsFree) {
        this.startListening(false, true);
      } else {
        this.transition("idle");
      }
      return;
    }
    this.stateTimer = window.setTimeout(() => this.waitForCooldown(version), 100);
  }

  cancelSpeech() {
    clearTimeout(this.watchdogTimer);
    clearTimeout(this.stateTimer);
    this.watchdogTimer = 0;
    this.stateTimer = 0;
    const hadSpeech = this.speechJobPending || this.speaking;
    this.speechVersion += 1;
    this.speechJobPending = false;
    this.speaking = false;
    if (hadSpeech) this.synthesis?.cancel();
    if (this.state === "speaking" || this.state === "cooldown") this.transition("idle");
  }

  interrupt() {
    if (this.state !== "speaking" && !this.speechJobPending) return false;
    this.cancelSpeech();
    this.manualListening = false;
    this.setMicStatus("Mic ready");
    return true;
  }

  isHandsFree() {
    return this.handsFree;
  }

  isSpeechPending() {
    return this.speechJobPending;
  }

  clearTimers() {
    clearTimeout(this.restartTimer);
    clearTimeout(this.stateTimer);
    clearTimeout(this.watchdogTimer);
    clearTimeout(this.voiceRetryTimer);
    this.restartTimer = 0;
    this.stateTimer = 0;
    this.watchdogTimer = 0;
    this.voiceRetryTimer = 0;
  }
}

export function createVoice(elements, onText, setUiState, onNotice) {
  let controller = window.__parthVoice;
  if (!controller || typeof controller.rebind !== "function") {
    controller = new ParthVoiceController();
    window.__parthVoice = controller;
  }
  controller.rebind(elements, onText, setUiState, onNotice);
  return controller;
}

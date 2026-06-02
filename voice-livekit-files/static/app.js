/**
 * Voice Bot Frontend with File Upload
 */

const { Room, RoomEvent, Track, ConnectionQuality, ConnectionState } = LivekitClient;

// UI elements
const orb = document.getElementById('orb');
const status = document.getElementById('status');
const startBtn = document.getElementById('startBtn');
const stopBtn = document.getElementById('stopBtn');
const muteBtn = document.getElementById('muteBtn');
const transcript = document.getElementById('transcript');
const connStatus = document.getElementById('connStatus');
const connText = document.getElementById('connText');
const statLatency = document.getElementById('statLatency');
const statQuality = document.getElementById('statQuality');
const statDuration = document.getElementById('statDuration');

// File upload elements
const dropZone = document.getElementById('dropZone');
const fileInput = document.getElementById('fileInput');
const dropContent = document.getElementById('dropContent');
const fileLoaded = document.getElementById('fileLoaded');
const fileName = document.getElementById('fileName');
const fileMeta = document.getElementById('fileMeta');
const removeFileBtn = document.getElementById('removeFileBtn');

const ROOM_NAME = 'voice-room';

// State
let room = null;
let isMuted = false;
let callStartTime = null;
let durationInterval = null;
let statsInterval = null;
const transcriptMap = new Map();

// ===== Helpers =====
function setOrb(state, label) {
  orb.className = `orb ${state}`;
  status.textContent = label;
}

function setConn(state, text) {
  connStatus.className = `conn-pill conn-pill-${state}`;
  connText.textContent = text;
}

function clearEmptyHint() {
  const hint = transcript.querySelector('.empty-hint');
  if (hint) hint.remove();
}

function upsertMessage(id, role, text) {
  clearEmptyHint();
  let msg = transcriptMap.get(id);
  if (!msg) {
    msg = document.createElement('div');
    msg.className = `message ${role}`;
    const tag = document.createElement('div');
    tag.className = 'message-tag';
    tag.textContent = role === 'user' ? 'You' : 'Assistant';
    const body = document.createElement('div');
    body.className = 'message-text';
    msg.append(tag, body);
    transcript.appendChild(msg);
    transcriptMap.set(id, msg);
  }
  msg.querySelector('.message-text').textContent = text;
  transcript.scrollTop = transcript.scrollHeight;
}

function showToast(message, type = 'success') {
  const toast = document.createElement('div');
  toast.className = `toast ${type}`;
  toast.textContent = message;
  document.body.appendChild(toast);
  setTimeout(() => toast.remove(), 3500);
}

function formatBytes(n) {
  if (n < 1024) return `${n} chars`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)}K chars`;
  return `${(n / 1024 / 1024).toFixed(1)}M chars`;
}

// ===== File Upload =====
async function uploadFile(file) {
  if (file.size > 5 * 1024 * 1024) {
    showToast('File too large (max 5MB)', 'error');
    return;
  }

  const formData = new FormData();
  formData.append('file', file);
  formData.append('room_name', ROOM_NAME);

  showToast('Uploading...', 'success');

  try {
    const res = await fetch('/api/upload', {
      method: 'POST',
      body: formData,
    });

    if (!res.ok) {
      const err = await res.text();
      throw new Error(err);
    }

    const data = await res.json();
    showFileLoaded(data.filename, data.chars);
    showToast(`Loaded ${data.filename}`, 'success');
  } catch (e) {
    console.error(e);
    showToast(`Upload failed: ${e.message}`, 'error');
  }
}

function showFileLoaded(name, chars) {
  fileName.textContent = name;
  fileMeta.textContent = formatBytes(chars);
  dropContent.classList.add('hidden');
  fileLoaded.classList.remove('hidden');
  dropZone.classList.add('has-file');
}

function showDropZone() {
  dropContent.classList.remove('hidden');
  fileLoaded.classList.add('hidden');
  dropZone.classList.remove('has-file');
  fileInput.value = '';
}

async function clearFile() {
  try {
    await fetch(`/api/upload?room_name=${encodeURIComponent(ROOM_NAME)}`, {
      method: 'DELETE',
    });
  } catch (e) { /* ignore */ }
  showDropZone();
  showToast('File removed', 'success');
}

// Click to upload
dropZone.addEventListener('click', (e) => {
  if (dropZone.classList.contains('has-file')) return;
  fileInput.click();
});

fileInput.addEventListener('change', (e) => {
  if (e.target.files[0]) uploadFile(e.target.files[0]);
});

// Drag and drop
['dragenter', 'dragover'].forEach(evt => {
  dropZone.addEventListener(evt, (e) => {
    e.preventDefault();
    if (!dropZone.classList.contains('has-file')) {
      dropZone.classList.add('drag-over');
    }
  });
});

['dragleave', 'drop'].forEach(evt => {
  dropZone.addEventListener(evt, (e) => {
    e.preventDefault();
    dropZone.classList.remove('drag-over');
  });
});

dropZone.addEventListener('drop', (e) => {
  if (dropZone.classList.contains('has-file')) return;
  if (e.dataTransfer.files[0]) {
    uploadFile(e.dataTransfer.files[0]);
  }
});

removeFileBtn.addEventListener('click', (e) => {
  e.stopPropagation();
  clearFile();
});

// ===== Duration / Stats =====
function formatDuration(seconds) {
  const m = Math.floor(seconds / 60).toString().padStart(2, '0');
  const s = Math.floor(seconds % 60).toString().padStart(2, '0');
  return `${m}:${s}`;
}

function startDurationTimer() {
  callStartTime = Date.now();
  durationInterval = setInterval(() => {
    statDuration.textContent = formatDuration((Date.now() - callStartTime) / 1000);
  }, 1000);
}

function stopDurationTimer() {
  if (durationInterval) clearInterval(durationInterval);
  durationInterval = null;
  statDuration.textContent = '00:00';
}

function startStatsTimer() {
  statsInterval = setInterval(async () => {
    if (!room || !room.localParticipant) return;
    const quality = room.localParticipant.connectionQuality;
    const qMap = {
      [ConnectionQuality.Excellent]: 'Excellent',
      [ConnectionQuality.Good]: 'Good',
      [ConnectionQuality.Poor]: 'Poor',
      [ConnectionQuality.Unknown]: '—',
    };
    statQuality.textContent = qMap[quality] || '—';

    try {
      const pubs = Array.from(room.localParticipant.audioTrackPublications.values());
      if (pubs.length > 0 && pubs[0].track) {
        const stats = await pubs[0].track.getRTCStatsReport();
        for (const report of stats.values()) {
          if (report.type === 'remote-inbound-rtp' && report.roundTripTime !== undefined) {
            statLatency.textContent = `${Math.round(report.roundTripTime * 1000)} ms`;
            break;
          }
        }
      }
    } catch (e) { /* ignore */ }
  }, 2000);
}

function stopStatsTimer() {
  if (statsInterval) clearInterval(statsInterval);
  statsInterval = null;
  statLatency.textContent = '—';
  statQuality.textContent = '—';
}

// ===== Connect =====
async function connect() {
  setOrb('connecting', 'Connecting...');
  setConn('connecting', 'Connecting...');
  startBtn.disabled = true;

  const res = await fetch('/api/join', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      room_name: ROOM_NAME,
      identity: `user-${Math.random().toString(36).slice(2, 8)}`,
    }),
  });

  if (!res.ok) throw new Error(`Server error: ${await res.text()}`);
  const { url, token } = await res.json();

  room = new Room({
    adaptiveStream: true,
    dynacast: true,
    audioCaptureDefaults: {
      echoCancellation: true,
      noiseSuppression: true,
      autoGainControl: true,
    },
  });

  setupRoomEvents(room);

  await room.connect(url, token);
  await room.localParticipant.setMicrophoneEnabled(true);

  setConn('connected', 'Connected · WebRTC');
  setOrb('listening', '● Listening...');
  stopBtn.disabled = false;
  muteBtn.disabled = false;

  startDurationTimer();
  startStatsTimer();
}

function setupRoomEvents(room) {
  room.on(RoomEvent.TrackSubscribed, (track) => {
    if (track.kind === Track.Kind.Audio) {
      const audioEl = track.attach();
      audioEl.autoplay = true;
      document.body.appendChild(audioEl);
      audioEl.play().catch(() => {});
    }
  });

  room.on(RoomEvent.ActiveSpeakersChanged, (speakers) => {
    if (!room || !room.localParticipant) return;
    const localId = room.localParticipant.identity;
    const botSpeaking = speakers.some(s => s.identity !== localId);
    if (botSpeaking) setOrb('speaking', '● Speaking...');
    else setOrb('listening', '● Listening...');
  });

  room.on(RoomEvent.TranscriptionReceived, (segments, participant) => {
    if (!segments) return;
    for (const seg of segments) {
      const localId = room.localParticipant.identity;
      const isUser = participant && participant.identity === localId;
      upsertMessage(seg.id, isUser ? 'user' : 'assistant', seg.text);
    }
  });

  room.on(RoomEvent.Disconnected, cleanup);

  room.on(RoomEvent.ConnectionStateChanged, (state) => {
    if (state === ConnectionState.Reconnecting) setConn('connecting', 'Reconnecting...');
    else if (state === ConnectionState.Connected) setConn('connected', 'Connected · WebRTC');
  });
}

async function disconnect() {
  if (room) {
    await room.disconnect();
    room = null;
  }
  cleanup();
}

function cleanup() {
  document.querySelectorAll('audio').forEach(a => a.remove());
  setOrb('idle', 'Click Start to begin');
  setConn('idle', 'Disconnected');
  startBtn.disabled = false;
  stopBtn.disabled = true;
  muteBtn.disabled = true;
  isMuted = false;
  muteBtn.textContent = 'Mute mic';
  stopDurationTimer();
  stopStatsTimer();
  transcriptMap.clear();
}

async function toggleMute() {
  if (!room) return;
  isMuted = !isMuted;
  await room.localParticipant.setMicrophoneEnabled(!isMuted);
  muteBtn.textContent = isMuted ? 'Unmute' : 'Mute mic';
  setOrb(isMuted ? 'idle' : 'listening', isMuted ? 'Mic muted' : '● Listening...');
}

startBtn.addEventListener('click', async () => {
  try {
    await connect();
  } catch (e) {
    console.error(e);
    setOrb('idle', `Error: ${e.message}`);
    setConn('idle', 'Connection failed');
    cleanup();
  }
});

stopBtn.addEventListener('click', disconnect);
muteBtn.addEventListener('click', toggleMute);

window.addEventListener('beforeunload', () => {
  if (room) disconnect();
});

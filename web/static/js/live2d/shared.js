/* Hearthside Live2D engine — the one state object every part of the engine shares (`shared.x`). */
export function safeGet(k) { try { return localStorage.getItem(k); } catch (_) { return null; } }
export function safeSet(k, v) { try { localStorage.setItem(k, v); } catch (_) {} }

export const shared = {
  pixiApp: null,
  live2dModel: null,
  modelStates: {},          // id -> {model, motionAssets, expressionAssets, idleMotionBank, emotionBanks, config, originalWidth, originalHeight}
  registry: [],             // /api/avatar/models payload
  ALL_EMOTIONS: [],
  currentId: null,

  motionAssets: [], expressionAssets: [], idleMotionBank: [], emotionBanks: {},
  mouthOpenParam: "ParamMouthOpenY", mouthFormParam: "ParamMouthForm",
  currentEmotion: null,
  activeExpressions: new Set(),
  lastPlayedMotionName: null, lastIdleMotionName: null,
  emotionMotionLoopInterval: null, idleMotionLoopInterval: null,
  emotionAudioPlaying: false,

  // lip sync
  lipSyncEnabled: false,
  wsAudioContext: null, wsAnalyser: null, wsAudioDataArray: null, wsGainNode: null,
  outputVolumeAnalyser: null, outputVolumeData: null,
  pendingMouthOpen: undefined, pendingMouthForm: undefined, lastMouthOpen: undefined, lastMouthForm: undefined,
  wsLipSyncBound: null,
  lipSyncCalibration: {
    sensitivity: parseFloat(safeGet("hearthside-lipSyncGain") || "1.5"),
    smoothing: 0.5,
    vowelParams: {
      A: { openness: 1.0, form: 0.0 },
      I: { openness: 0.35, form: 1.0 },
      U: { openness: 0.45, form: -1.0 },
      E: { openness: 0.6, form: 0.6 },
      O: { openness: 0.8, form: -0.6 },
    },
  },

  // audio queue
  audioQueue: [],
  audioPlaying: false,
  currentAudioSource: null,
  currentMeta: null,        // meta of the chunk being played (for ack suppression on flush)

  // callbacks
  onChunkStart: null, onChunkEnd: null, onQueueEmpty: null, onModelChange: null,
  areaEl: null, canvasEl: null,

  // the Use page's lock: while set, a drag, the wheel or a pinch never moves or zooms her,
  // and the wheel / a finger fall through to the page so it scrolls
  viewLocked: false,

  // her "Loading" emote (per-frame parameter overlays)
  busyOn: false, busyName: null, busyMotion: null,
};

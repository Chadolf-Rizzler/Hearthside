// Starts every page, after the other scripts (index.html and the other pages load them in order before this one).
singleTab();
const translated = translate();
translated.then(() => Promise.allSettled([
  setupUi(), applyBackground(), showStatus(), showIssues(), setupChat(), setupClear(), setupVoice(), window.setupCamera?.(), setupReminders(), setupSettings(), showTimings(), setupPacks(), setupBackup(), setupPersona(), setupEmotions(), setupDocuments(), setupTools(), showMuse(), showTasks(), setupTelegram(), setupHome(), setupHermes(), showAgent(), setupApp(), setupNotifications(), window.setupWelcome?.(), window.setupVoiceList?.(), window.setupMemory?.(),
])).then((results) => {
  // One part failing (the server went away mid-load) must not stop the others nor go unreported.
  for (const r of results) if (r.status === "rejected") console.warn(r.reason);
});

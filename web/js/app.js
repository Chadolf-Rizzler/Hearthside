// Starts every page, after the other scripts (index.html and the other pages load them in order before this one).
singleTab();
const translated = translate();
translated.then(() => Promise.all([
  setupUi(), applyStyle(), showStatus(), showIssues(), setupChat(), setupVoice(), setupReminders(), setupSettings(), showTimings(), setupPacks(), setupDocuments(), setupTools(), showMuse(), setupBond(), setupTelegram(), setupHermes(), showAgent(), setupApp(), setupNotifications(),
]));

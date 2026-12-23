// Prefs for the translucent chrome in userChrome.css. Firefox copies these into prefs.js on every start;
// to undo, delete this file and set them back in about:config.
user_pref("toolkit.legacyUserProfileCustomizations.stylesheets", true); // load chrome/userChrome.css
user_pref("widget.transparent-windows", true); // give the window an alpha channel (it is opaque without this)

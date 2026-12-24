// Theme: runs before the first paint, so the page never flashes the wrong theme.
// The stored choice wins; otherwise the operating system's preference. The
// toggle button in the header is wired by app.js (setTheme below).
"use strict";
(function () {
  const KEY = "observation-dashboard-theme";
  let stored = null;
  try { stored = localStorage.getItem(KEY); } catch (e) { /* storage unavailable: follow the system */ }
  const system = window.matchMedia && window.matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark";
  document.documentElement.setAttribute("data-theme", stored === "light" || stored === "dark" ? stored : system);
  window.setTheme = function (theme) {
    document.documentElement.setAttribute("data-theme", theme);
    try { localStorage.setItem(KEY, theme); } catch (e) { /* the choice lasts for this page only */ }
  };
}());

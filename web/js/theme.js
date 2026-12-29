// Apply an explicit preference before first paint. Auto mode uses the brand media query.
try {
  const theme = localStorage.getItem("kilidown-theme");
  if (theme === "light" || theme === "dark") document.documentElement.dataset.theme = theme;
} catch { /* A local session can run without storage. */ }

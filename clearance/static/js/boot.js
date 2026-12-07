// Runs before first paint: lets CSS hide scroll-reveal content only when JS is available.
document.documentElement.classList.add("js");
// Collapsed sidebar: the user's saved choice, otherwise collapsed on mid-size screens.
try {
  const pref = localStorage.getItem("mtu.sidebar");
  if (pref === "mini" || (pref === null && window.innerWidth > 960 && window.innerWidth < 1240)) document.documentElement.classList.add("side-mini");
} catch (e) { /* storage blocked: keep the default */ }

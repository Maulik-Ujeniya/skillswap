"use strict";
// Keep shared progressive enhancements here; navigation works without JavaScript.
document.querySelectorAll("[data-current-year]").forEach((element) => {
  element.textContent = new Date().getFullYear();
});

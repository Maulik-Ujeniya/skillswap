"use strict";
// The existing theme button now uses the shared controller in interface.js.
// Guest-homepage disclosure only; the shared script retains breakpoint handling.
const homeMenu = document.querySelector('[data-home-menu]');
if (homeMenu) {
  const compactHomeNav = window.matchMedia('(max-width: 1199px)');
  homeMenu.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && compactHomeNav.matches) {
      homeMenu.open = false;
      homeMenu.querySelector('summary').focus();
    }
  });
  document.addEventListener('click', (event) => {
    if (compactHomeNav.matches && !homeMenu.contains(event.target)) homeMenu.open = false;
  });
  homeMenu.querySelectorAll('a').forEach((link) => link.addEventListener('click', () => {
    if (compactHomeNav.matches) homeMenu.open = false;
  }));
}

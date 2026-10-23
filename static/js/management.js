// Native disclosure stays usable without JavaScript. Collapse it on mobile.
const managementMenu = document.querySelector('.management-menu');
if (managementMenu) {
  const mobile = window.matchMedia('(max-width: 767px)');
  const updateNavigation = () => { managementMenu.open = !mobile.matches; };
  updateNavigation();
  mobile.addEventListener('change', updateNavigation);
}

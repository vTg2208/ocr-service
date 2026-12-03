(() => {
  const menus = [...document.querySelectorAll('.workspace-menu')];

  document.addEventListener('click', (event) => {
    const selectedLink = event.target.closest('.workspace-menu-panel a');
    menus.forEach((menu) => {
      if (menu.open && (!menu.contains(event.target) || selectedLink)) {
        const restoreFocus = selectedLink && menu.contains(document.activeElement);
        menu.open = false;
        if (restoreFocus) menu.querySelector('summary').focus();
      }
    });
  });

  document.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape' || event.defaultPrevented) return;
    const menu = menus.find((item) => item.open && item.contains(document.activeElement));
    if (menu) {
      menu.open = false;
      menu.querySelector('summary').focus();
    }
  });
})();

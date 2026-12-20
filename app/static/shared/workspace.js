(() => {
  const menus = [...document.querySelectorAll('.workspace-menu')];

  const navigation = document.getElementById('workspaceNav');
  if (navigation) {
    const toggle = document.createElement('button');
    toggle.type = 'button';
    toggle.className = 'workspace-nav-toggle';
    toggle.setAttribute('aria-controls', navigation.id);
    const label = document.createElement('span');
    toggle.append(label);

    function updateLabel() {
      const active = navigation.querySelector('[aria-current="page"], [aria-pressed="true"], .active');
      label.textContent = active?.textContent.trim() || 'Workspace navigation';
      toggle.setAttribute('aria-label', 'Workspace navigation: ' + label.textContent);
    }

    function setOpen(open) {
      toggle.setAttribute('aria-expanded', String(open));
      navigation.classList.toggle('workspace-nav-open', open);
    }

    toggle.addEventListener('click', () => setOpen(!navigation.classList.contains('workspace-nav-open')));
    navigation.addEventListener('click', (event) => {
      if (event.target.closest('.workspace-link') && getComputedStyle(toggle).display !== 'none') {
        setOpen(false);
        if (navigation.contains(document.activeElement)) toggle.focus();
      }
    });
    document.addEventListener('click', (event) => {
      if (!navigation.contains(event.target) && !toggle.contains(event.target)) setOpen(false);
    });
    document.addEventListener('keydown', (event) => {
      if (event.defaultPrevented || event.key !== 'Escape' || !navigation.classList.contains('workspace-nav-open')) return;
      if (!navigation.contains(document.activeElement) && document.activeElement !== toggle) return;
      setOpen(false);
      toggle.focus();
    });
    new MutationObserver(updateLabel).observe(navigation, {
      subtree: true, attributes: true, attributeFilter: ['aria-current', 'aria-pressed', 'class'],
    });
    updateLabel();
    setOpen(false);
    navigation.before(toggle);
    navigation.classList.add('workspace-nav-enhanced');
  }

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

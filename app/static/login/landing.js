(() => {
  const scene = document.getElementById('previewScene');
  const description = document.getElementById('previewDescription');
  const controls = document.querySelectorAll('[data-preview]');
  const captions = {
    document: 'Review the survey and subdivision fields alongside the scanned source record.',
    boundary: 'Compare a mapped claim boundary with nearby parcels and satellite evidence.',
    planning: 'Check verified case facts and scheme criteria before making an advisory referral.',
  };

  controls.forEach((control) => control.addEventListener('click', () => {
    const view = control.dataset.preview;
    scene.dataset.view = view;
    description.textContent = captions[view];
    controls.forEach((item) => item.setAttribute('aria-pressed', String(item === control)));
  }));
})();

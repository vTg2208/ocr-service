(() => {
  const $ = (id) => document.getElementById(id);
  const form = $('loginForm');
  const username = $('username');
  const password = $('password');
  const displayName = $('displayName');
  const phone = $('phone');
  const accessCode = $('accessCode');
  const passwordToggle = $('passwordToggle');
  const status = $('loginStatus');
  const submit = $('loginButton');
  const modeButtons = document.querySelectorAll('[data-mode]');
  const copy = {
    login: ['Sign in', 'Community members and registry staff sign in here. Your account opens your assigned workspace.', 'Sign in'],
    register: ['Create an account', 'Save your plots, follow review updates, and ask for help.', 'Create my account'],
    staff: ['Staff demo', 'Use your project access code to open the staff workspace.', 'Enter staff workspace'],
  };
  let mode = 'login';

  function showStatus(message = '', state = '') {
    status.dataset.state = state;
    status.textContent = message;
  }

  function showPassword(visible) {
    password.type = visible ? 'text' : 'password';
    passwordToggle.textContent = visible ? 'Hide' : 'Show';
    passwordToggle.setAttribute('aria-label', visible ? 'Hide password' : 'Show password');
  }

  function selectMode(nextMode) {
    mode = nextMode;
    const registering = mode === 'register';
    const staff = mode === 'staff';
    const [title, description, action] = copy[mode];
    modeButtons.forEach((button) => button.setAttribute('aria-pressed', String(button.dataset.mode === mode)));
    $('nameGroup').hidden = displayName.disabled = phone.disabled = !registering;
    phone.required = registering;
    $('accountGroup').hidden = username.disabled = password.disabled = staff;
    $('staffGroup').hidden = accessCode.disabled = !staff;
    username.required = password.required = !staff;
    displayName.required = registering;
    accessCode.required = staff;
    username.minLength = 3;
    if (registering) {
      username.removeAttribute?.('pattern');
      username.setAttribute('aria-describedby', 'usernameHelp');
      password.setAttribute('aria-describedby', 'passwordHelp');
    } else {
      username.removeAttribute?.('pattern');
      username.removeAttribute?.('aria-describedby');
      password.removeAttribute?.('aria-describedby');
    }
    password.minLength = registering ? 10 : 1;
    password.autocomplete = registering ? 'new-password' : 'current-password';
    $('usernameHelp').hidden = $('passwordHelp').hidden = !registering;
    $('loginTitle').textContent = title;
    $('loginDescription').textContent = description;
    submit.textContent = action;
    showPassword(false);
    showStatus();
  }

  passwordToggle.hidden = false;
  selectMode('login');
  passwordToggle.addEventListener('click', () => showPassword(password.type === 'password'));
  modeButtons.forEach((button) => button.addEventListener('click', () => {
    if (!submit.disabled && button.dataset.mode !== mode) selectMode(button.dataset.mode);
  }));

  fetch('/api/auth/config').then((response) => {
    if (!response.ok) throw new Error('Sign-in configuration unavailable');
    return response.json();
  }).then((config) => {
    const localEnabled = config.local_auth_enabled === true;
    const demoEnabled = false;
    const oidcEnabled = config.oidc_enabled === true;
    $('oidcSignIn').hidden = !oidcEnabled;
    if (oidcEnabled) $('oidcSignInLink').href = config.oidc_login_url;
    modeButtons.forEach((button) => {
      button.hidden = button.dataset.mode === 'staff' ? !demoEnabled : !localEnabled;
    });
    $('loginModes').hidden = !localEnabled;
    form.hidden = !localEnabled && !demoEnabled;
    if (!localEnabled && demoEnabled) selectMode('staff');
    if (form.hidden) {
      $('loginDescription').textContent = oidcEnabled
        ? 'Use your organisation account to access AranyaSetu.'
        : 'Contact your administrator for access to AranyaSetu.';
    }
  }).catch(() => {
    if (!status.dataset.state) showStatus('Sign-in options could not be loaded. Refresh to try again.', 'error');
  });

  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (submit.disabled) return;
    const submittedMode = mode;
    const registering = submittedMode === 'register';
    if (registering && !displayName.value.trim()) {
      showStatus('Enter your name to create an account.', 'error');
      displayName.focus();
      return;
    }
    const staff = submittedMode === 'staff';
    const payload = staff ? { access_code: accessCode.value } : {
      email: username.value.trim().toLowerCase(),
      password: password.value,
      ...(registering ? { display_name: displayName.value.trim(), phone: phone.value.trim() } : {}),
    };
    submit.disabled = true;
    modeButtons.forEach((button) => { button.disabled = true; });
    form.setAttribute('aria-busy', 'true');
    showStatus(registering ? 'Creating your account…' : 'Signing in…', 'pending');
    try {
      const response = await fetch(`/api/auth/${staff ? 'demo-login' : submittedMode}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const body = await response.json().catch(() => ({}));
      if (!response.ok) {
        const detail = body.message || body.detail;
        const validation = Array.isArray(detail)
          ? detail.map((item) => `${(item.loc || []).filter((part) => part !== 'body').join(' ')}: ${item.msg}`).join(' ')
          : null;
        throw new Error(typeof detail === 'string' ? detail : validation || `The request failed (${response.status}). Please try again.`);
      }
      window.location.assign(body.redirect || '/fra');
    } catch (error) {
      showStatus(error instanceof TypeError ? 'Cannot reach the server. Check your connection and try again.' : error.message, 'error');
    } finally {
      submit.disabled = false;
      modeButtons.forEach((button) => { button.disabled = false; });
      form.setAttribute('aria-busy', 'false');
    }
  });
})();

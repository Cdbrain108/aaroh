const PASSCODE_KEY = 'aaroh_passcode_auth';
const CORRECT_PASSCODE = '7440';

function initPasscodeGate() {
  const gateEl = document.getElementById('passcode-gate');
  const inputEl = document.getElementById('passcode-input');
  const submitBtn = document.getElementById('passcode-submit-btn');
  const errorEl = document.getElementById('passcode-error');

  if (!gateEl) return;

  const savedAuth = localStorage.getItem(PASSCODE_KEY);
  if (savedAuth === CORRECT_PASSCODE) {
    gateEl.classList.add('unlocked');
    return;
  }

  function verify() {
    const val = (inputEl ? inputEl.value : '').trim();
    if (val === CORRECT_PASSCODE) {
      localStorage.setItem(PASSCODE_KEY, CORRECT_PASSCODE);
      if (errorEl) errorEl.style.display = 'none';
      gateEl.classList.add('unlocked');
    } else {
      if (errorEl) errorEl.style.display = 'flex';
      if (inputEl) {
        inputEl.value = '';
        inputEl.focus();
      }
    }
  }

  if (submitBtn) submitBtn.addEventListener('click', verify);
  if (inputEl) {
    inputEl.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') verify();
    });
    setTimeout(() => inputEl.focus(), 300);
  }
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', initPasscodeGate);
} else {
  initPasscodeGate();
}


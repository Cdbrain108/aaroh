// Aaroh (आरोह) Live In-Browser Form Auto-Filler
// Candidate: Anuj Kesharwani (B.Tech AI 2024)
(function() {
  const profile = {
    first_name: "Anuj",
    last_name: "Kesharwani",
    full_name: "Anuj Kesharwani",
    email: "anujkeshari786@gmail.com",
    phone: "+91 7440620031",
    location: "Hyderabad, Telangana, India",
    linkedin: "https://www.linkedin.com/in/anuj-kesharwani-3a5245206",
    github: "https://github.com/anujkeshari786",
    portfolio: "https://argus-eda.web.app",
    education: "Bachelor of Technology in Artificial Intelligence",
    grad_year: "2024",
    cgpa: "8.87",
    experience_years: "0.5",
    notice_period: "0",
    work_auth: "Yes",
    sponsorship: "Yes",
    pitch: "June 2024 B.Tech AI graduate (8.87 CGPA) with production deployments in LangGraph multi-agent architectures, LoRA fine-tuned RAG pipelines, and sandboxed code agents. Immediate joining availability (0-day notice period)."
  };

  let filledCount = 0;

  function setInputValue(el, val) {
    if (!el || el.disabled || el.readOnly) return false;
    el.focus();
    
    // React 16+ value setter bypass
    const nativeInputValueSetter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value")?.set;
    const nativeTextAreaValueSetter = Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, "value")?.set;
    
    if (el.tagName === 'TEXTAREA' && nativeTextAreaValueSetter) {
      nativeTextAreaValueSetter.call(el, val);
    } else if (nativeInputValueSetter) {
      nativeInputValueSetter.call(el, val);
    } else {
      el.value = val;
    }

    el.dispatchEvent(new Event('input', { bubbles: true }));
    el.dispatchEvent(new Event('change', { bubbles: true }));
    el.dispatchEvent(new Event('blur', { bubbles: true }));

    // Highlight field with glowing green border
    el.style.border = '2px solid #10b981';
    el.style.boxShadow = '0 0 10px rgba(16, 185, 129, 0.45)';
    el.style.backgroundColor = 'rgba(16, 185, 129, 0.04)';
    el.style.transition = 'all 0.3s ease';
    filledCount++;
    return true;
  }

  function getFieldText(el) {
    const parts = [
      el.name || '',
      el.id || '',
      el.placeholder || '',
      el.getAttribute('aria-label') || '',
      el.getAttribute('data-qa') || '',
      el.getAttribute('autocomplete') || ''
    ];
    // Check preceding or parent label
    if (el.id) {
      const lbl = document.querySelector(`label[for="${el.id}"]`);
      if (lbl) parts.push(lbl.innerText);
    }
    const parentLabel = el.closest('label');
    if (parentLabel) parts.push(parentLabel.innerText);
    const prev = el.previousElementSibling;
    if (prev && prev.innerText && prev.innerText.length < 100) parts.push(prev.innerText);
    return parts.join(' ').toLowerCase();
  }

  // Scan all inputs and textareas
  const inputs = document.querySelectorAll('input:not([type="hidden"]):not([type="submit"]):not([type="checkbox"]):not([type="radio"]), textarea');
  inputs.forEach(input => {
    const text = getFieldText(input);

    if (text.includes('first name') || text.includes('given name') || text.includes('fname')) {
      setInputValue(input, profile.first_name);
    } else if (text.includes('last name') || text.includes('family name') || text.includes('surname') || text.includes('lname')) {
      setInputValue(input, profile.last_name);
    } else if (text.includes('full name') || (text.includes('name') && !text.includes('company') && !text.includes('user') && !text.includes('file'))) {
      setInputValue(input, profile.full_name);
    } else if (text.includes('email') || text.includes('e-mail')) {
      setInputValue(input, profile.email);
    } else if (text.includes('phone') || text.includes('mobile') || text.includes('contact number') || text.includes('tel')) {
      setInputValue(input, profile.phone);
    } else if (text.includes('linkedin')) {
      setInputValue(input, profile.linkedin);
    } else if (text.includes('github') || text.includes('git profile')) {
      setInputValue(input, profile.github);
    } else if (text.includes('portfolio') || text.includes('website') || text.includes('personal site') || text.includes('other website')) {
      setInputValue(input, profile.portfolio);
    } else if (text.includes('location') || text.includes('city') || text.includes('address')) {
      setInputValue(input, profile.location);
    } else if (text.includes('notice period') || text.includes('how soon') || text.includes('start date')) {
      setInputValue(input, profile.notice_period);
    } else if (text.includes('cgpa') || text.includes('gpa') || text.includes('grade')) {
      setInputValue(input, profile.cgpa);
    } else if (text.includes('degree') || text.includes('qualification') || text.includes('major')) {
      setInputValue(input, profile.education);
    } else if (text.includes('cover letter') || text.includes('why join') || text.includes('pitch') || text.includes('about yourself') || text.includes('summary')) {
      setInputValue(input, profile.pitch);
    }
  });

  // Handle select dropdowns
  const selects = document.querySelectorAll('select');
  selects.forEach(sel => {
    const text = (sel.name + ' ' + (sel.id || '') + ' ' + (sel.getAttribute('aria-label') || '')).toLowerCase();
    Array.from(sel.options).forEach((opt, idx) => {
      const optText = opt.text.toLowerCase();
      if ((text.includes('notice') && (optText.includes('immediate') || optText.includes('0 days') || optText.includes('15 days'))) ||
          (text.includes('experience') && (optText.includes('0') || optText.includes('1') || optText.includes('fresher') || optText.includes('entry'))) ||
          (text.includes('authorized') && (optText.includes('yes') || optText.includes('eligible')))) {
        sel.selectedIndex = idx;
        sel.dispatchEvent(new Event('change', { bubbles: true }));
        sel.style.border = '2px solid #10b981';
      }
    });
  });

  // Floating notification badge
  const existingBadge = document.getElementById('aaroh-autofill-hud');
  if (existingBadge) existingBadge.remove();

  const hud = document.createElement('div');
  hud.id = 'aaroh-autofill-hud';
  hud.style.cssText = `
    position: fixed;
    top: 20px;
    right: 20px;
    z-index: 9999999;
    background: #0f1713;
    border: 1.5px solid #10b981;
    border-radius: 12px;
    padding: 14px 20px;
    color: #f4f6f4;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    box-shadow: 0 10px 35px rgba(0,0,0,0.7), 0 0 20px rgba(16,185,129,0.3);
    display: flex;
    align-items: center;
    gap: 12px;
    animation: slideIn 0.3s ease-out;
  `;
  hud.innerHTML = `
    <span style="font-size: 24px;">🛡️</span>
    <div>
      <div style="font-weight: 700; color: #10b981; font-size: 14px;">Aaroh Personal Auto-Fill Active!</div>
      <div style="font-size: 12px; color: #95a59c;">Filled <strong>${filledCount}</strong> fields for Anuj Kesharwani. Review &amp; click <strong>Submit</strong>!</div>
    </div>
    <button onclick="this.parentElement.remove()" style="background: none; border: none; color: #95a59c; cursor: pointer; font-size: 18px; margin-left: 8px;">✕</button>
  `;
  document.body.appendChild(hud);

  console.log(`[Aaroh] Form auto-filled (${filledCount} fields). Ready for human review & submit.`);
})();


// Нижняя форма использует уже смонтированные поля и штатные обработчики разделов.
import {el, icon, on, recordDraft, setSection, state} from './panel.js';
import {checkReference} from './image.js';

const modes = [
  ['auto', 'Авто', 'spark'], ['code', 'Код', 'code'],
  ['scene', '3D', 'cube'], ['image', 'Изображение', 'picture'],
];
const prompts = {code: 'code-request', scene: 'scene-prompt', image: 'image-prompt'};
const autoPlaceholder = 'Опишите, что нужно сделать. Например: «Кронштейн для полки с двумя отверстиями» или «Портрет рыцаря, масляная живопись»';

export function detectSection(text) {
  if (/фоторедактор|фотошоп|программ|приложен|скрипт|тест|код|функци/i.test(text)) return 'code';
  if (/\bSTL\b|3[дd]|кронштейн|3D-модел|объ[её]мн.*модел|деталь.*печат/i.test(text)) return 'scene';
  if (/нарисуй|иллюстрац|портрет|акварел|изображени|постер/i.test(text)) return 'image';
  return 'code';
}

export function mountComposer(root, sectionRoots) {
  const forms = {};
  const storedMode = sessionStorage.getItem('agentos-composer-mode');
  let auto = storedMode === 'auto' || (storedMode === null && !sessionStorage.getItem('agentos-section'));
  const narrow = matchMedia('(max-width: 620px)');
  const sceneWide = matchMedia('(min-width: 900px)');
  function setAuto(value) {
    auto = value;
    sessionStorage.setItem('agentos-composer-mode', value ? 'auto' : 'manual');
  }
  const switcher = el('div', {id: 'section-switch', class: 'switch', role: 'group', 'aria-label': 'Тип задачи'});
  const buttons = modes.map(([key, label, glyph]) => el('button', {
    type: 'button', dataset: {section: key}, 'aria-pressed': 'false', 'aria-label': label,
    onclick: () => { setAuto(key === 'auto'); setSection(auto ? 'code' : key); },
  }, icon(glyph), el('span', {text: label})));
  switcher.append(...buttons);
  switcher.addEventListener('keydown', event => {
    if (!['ArrowLeft', 'ArrowRight'].includes(event.key)) return;
    const index = buttons.indexOf(document.activeElement);
    const next = buttons[(index + (event.key === 'ArrowRight' ? 1 : 3)) % buttons.length];
    event.preventDefault(); next.click(); next.focus();
  });

  for (const [name, nodes] of Object.entries(sectionRoots)) {
    const form = nodes.form.querySelector('form');
    const prompt = form.querySelector('#' + prompts[name]);
    const submit = form.querySelector('[type=submit]');
    const ready = submit.closest('.submit-row').parentElement;
    const label = prompt.closest('label');
    const placeholder = prompt.placeholder;
    prompt.setAttribute('aria-label', label.querySelector('span').textContent);
    prompt.classList.add('composer-input');
    label.remove();
    const submitRow = submit.closest('.submit-row');
    const controls = el('div', {class: 'composer-options', id: 'options-' + name, hidden: true}, [...form.children]);
    const unavailable = name !== 'code' ? [...controls.children].find(node => node.classList.contains('form-card') && node !== ready) : null;
    if (unavailable) unavailable.classList.add('composer-not-ready');
    submitRow.remove();
    submit.classList.add('composer-send');
    submit.setAttribute('aria-label', 'Отправить');
    submit.replaceChildren(icon('send'), el('span', {text: 'Отправить'}));
    const parameters = el('button', {
      type: 'button', class: 'btn composer-aux', 'aria-controls': controls.id, 'aria-expanded': 'false',
      'aria-label': 'Параметры', onclick: () => showOptions(name, controls.hidden),
    }, icon('sliders'), el('span', {text: 'Параметры'}));
    const photo = el('button', {
      type: 'button', class: 'btn composer-aux', 'aria-label': 'Прикрепить фото',
      onclick: () => {
        if (name !== 'scene') {
          setAuto(false);
          const text = prompt.value;
          setSection('scene');
          if (text && !forms.scene.prompt.value) {
            forms.scene.prompt.value = text;
            recordDraft('scene');
          }
        }
        const input = forms.scene.form.querySelector('#scene-reference');
        showOptions('scene', true);
        if (input.disabled) forms.scene.options.querySelector('button')?.focus();
        else input.click();
      },
    }, icon('clip'), el('span', {text: 'Фото'}));
    // В разделе изображений доступность загрузки зависит от отдельного 3D-процесса.
    if (name === 'image') photo.title = 'Фото-референс открывает задачу 3D';
    const slot = el('div', {class: 'composer-modes'});
    const toolbar = el('div', {class: 'composer-tools'}, slot, photo, parameters,
      el('span', {class: 'composer-shortcut muted', text: 'Ctrl+Enter'}), submit);
    forms[name] = {form, prompt, submit, options: controls, parameters, slot, ready, placeholder, unavailable};
    form.className = 'composer-form';
    form.replaceChildren(prompt, controls, toolbar);
    if (unavailable) {
      const note = el('p', {class: 'composer-notice muted', role: 'status', hidden: true});
      form.prepend(note);
      const refresh = () => {
        note.hidden = !ready.hidden;
        if (ready.hidden) note.textContent = unavailable.querySelector('p')?.textContent || 'Проверьте доступность в параметрах.';
        else note.textContent = '';
      };
      new MutationObserver(refresh).observe(controls, {childList: true, subtree: true, attributes: true, attributeFilter: ['hidden']});
      refresh();
    }
    form.addEventListener('invalid', () => showOptions(name, true), true);
    form.addEventListener('agentos-composer-options', () => showOptions(name, true));
    if (name !== 'code') prompt.addEventListener('keydown', event => {
      if ((event.ctrlKey || event.metaKey) && event.key === 'Enter') {
        event.preventDefault();
        if (!submit.disabled) form.requestSubmit(submit);
      }
    });
    form.addEventListener('submit', event => {
      if (auto && name === 'code') {
        const destination = detectSection(prompt.value);
        if (destination !== name) {
          event.preventDefault();
          event.stopImmediatePropagation();
          const text = prompt.value;
          setAuto(false);
          setSection(destination);
          const target = forms[destination];
          target.prompt.value = text;
          target.prompt.dispatchEvent(new Event('input', {bubbles: true}));
          // Готовность другого движка проверяется уже в его форме.
          showOptions(destination, true);
          target.prompt.focus();
          return;
        }
      }
      if (!state.connected || (name !== 'code' && ready.hidden)) {
        event.preventDefault();
        event.stopImmediatePropagation();
        showOptions(name, true);
      }
    }, true);
  }

  const photoDraft = el('div', {class: 'composer-attachment', hidden: true});
  forms.scene.prompt.after(photoDraft);
  forms.scene.form.addEventListener('agentos-reference', event => {
    const value = event.detail;
    photoDraft.hidden = !value;
    photoDraft.replaceChildren(...(value ? [el('img', {src: value.url, alt: ''}), el('span', {text: value.name}),
      el('button', {type: 'button', class: 'btn btn-outline btn-small', 'aria-label': 'Убрать вложение', text: 'Убрать',
        onclick: () => forms.scene.form.dispatchEvent(new CustomEvent('agentos-clear-photo', {bubbles: true}))})] : []));
  });
  for (const target of [root, document.getElementById('work-col')]) {
    target.addEventListener('dragover', event => {
      if (event.dataTransfer?.types.includes('Files')) event.preventDefault();
    });
    target.addEventListener('drop', event => {
      if (event.defaultPrevented || !event.dataTransfer?.types.includes('Files')) return;
      event.preventDefault();
      const file = event.dataTransfer.files[0];
      if (!file || !state.connected || !checkReference(file)) return;
      if (state.section !== 'scene') {
        const text = forms[state.section]?.prompt.value;
        setAuto(false);
        setSection('scene');
        if (text && !forms.scene.prompt.value) {
          forms.scene.prompt.value = text;
          recordDraft('scene');
        }
      }
      forms.scene.form.dispatchEvent(new CustomEvent('agentos-accept-photo', {bubbles: true, detail: file}));
    });
  }

  function showOptions(name, open) {
    const item = forms[name];
    if (!item) return;
    item.options.hidden = !open;
    item.parameters.setAttribute('aria-expanded', String(open));
  }

  function render(name) {
    for (const key of Object.keys(forms)) if (key !== name) showOptions(key, false);
    root.closest('.dock').hidden = !forms[name];
    if (!forms[name]) return;
    forms[name].slot.append(switcher);
    forms[name].prompt.placeholder = auto ? (narrow.matches ? 'Опишите, что нужно сделать' : autoPlaceholder) : forms[name].placeholder;
    for (const button of buttons) button.setAttribute('aria-pressed', String(button.dataset.section === (auto ? 'auto' : name)));
  }

  on('section', name => {
    if (name && name !== 'code' && forms[name]) setAuto(false);
    render(name);
    if (name === 'scene') showOptions('scene', sceneWide.matches);
  });
  on('project', () => { for (const name of Object.keys(forms)) showOptions(name, name === 'scene' && state.section === 'scene' && sceneWide.matches); });
  sceneWide.addEventListener('change', () => {
    if (state.section === 'scene') showOptions('scene', sceneWide.matches);
  });
  narrow.addEventListener('change', () => render(state.view === 'workspace' ? '' : state.section));
  document.addEventListener('pointerdown', event => {
    if (state.section === 'scene' && sceneWide.matches) return;
    if (!root.contains(event.target)) showOptions(state.section, false);
  });
  document.addEventListener('keydown', event => {
    if (state.section === 'scene' && sceneWide.matches) return;
    const item = forms[state.section];
    if (event.key === 'Escape' && item && !item.options.hidden) {
      showOptions(state.section, false);
      item.parameters.focus();
    }
  });
}

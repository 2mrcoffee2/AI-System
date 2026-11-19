// Встроенное подтверждение. Данные отображаются как текст, решение возвращается вызывающему коду.
import {el} from './panel.js';

let active = false;

function openDialog({title, text, inputLabel, value = '', word, submitLabel, result}) {
  if (active) return Promise.resolve(null);
  active = true;
  const trigger = document.activeElement;
  const dialog = el('dialog', {id: 'action-dialog', class: 'dialog', 'aria-modal': 'true',
    'aria-labelledby': 'action-dialog-title', 'aria-describedby': text ? 'action-dialog-message' : null});
  const input = inputLabel ? el('input', {id: 'action-dialog-input', value, autocomplete: 'off', spellcheck: 'false'}) : null;
  const accept = el('button', {type: 'submit', class: 'btn btn-primary', text: submitLabel, disabled: word !== undefined});
  const cancel = el('button', {type: 'button', class: 'btn btn-outline', text: 'Отмена'});
  const form = el('form', {class: 'dialog-body'},
    el('h2', {class: 'card-title', id: 'action-dialog-title', text: title}),
    text ? el('p', {class: 'dialog-message', id: 'action-dialog-message', text}) : null,
    input ? el('label', {class: 'field', for: input.id}, el('span', {text: inputLabel}), input) : null,
    el('div', {class: 'actions'}, cancel, accept));
  dialog.append(form);
  return new Promise(resolve => {
    let decision = null;
    const finish = value => {
      decision = value;
      dialog.close();
    };
    input?.addEventListener('input', () => {
      if (word !== undefined) accept.disabled = input.value !== word;
    });
    form.addEventListener('submit', event => {
      event.preventDefault();
      if (!accept.disabled) finish(result(input?.value));
    });
    cancel.addEventListener('click', () => finish(null));
    dialog.addEventListener('cancel', event => {
      event.preventDefault();
      finish(null);
    });
    dialog.addEventListener('close', () => {
      active = false;
      dialog.remove();
      if (trigger?.isConnected) trigger.focus({preventScroll: true});
      resolve(decision);
    }, {once: true});
    dialog.addEventListener('keydown', event => {
      if (event.key !== 'Tab') return;
      const controls = [input, cancel, accept].filter(control => control && !control.disabled);
      const index = controls.indexOf(document.activeElement);
      const step = event.shiftKey ? -1 : 1;
      event.preventDefault();
      controls[(index + step + controls.length) % controls.length].focus();
    });
    document.body.append(dialog);
    dialog.showModal();
    if (input) { input.focus(); input.select(); }
    else cancel.focus();
  });
}

/** Подтверждение с необязательным вводом точного слова. */
export async function confirmAction(title, text, {word} = {}) {
  return Boolean(await openDialog({title, text, word, inputLabel: word === undefined ? null : 'Введите имя «' + word + '»',
    submitLabel: 'Подтвердить', result: () => true}));
}

/** Запрос значения для действий, которым нужен ввод, например имя файла. */
export function askText(title, label, value) {
  return openDialog({title, inputLabel: label, value, submitLabel: 'Сохранить', result: raw => raw.trim() || null});
}

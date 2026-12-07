// Черновики привязаны к паре проект/раздел. Запись никогда не использует текущий проект.
export function projectDrafts(api, delay = 350) {
  const projects = new Map();
  const endpoint = project => '/projects/' + encodeURIComponent(project) + '/ui-state';
  function entry(project) {
    if (!projects.has(project)) projects.set(project, {values: {}, writes: new Map(), loaded: false});
    return projects.get(project);
  }
  async function load(project) {
    const item = entry(project);
    if (!project || item.loaded) return item.values;
    item.read ||= api(endpoint(project)).then(values => {
      item.values = {...values, ...item.values};
      item.loaded = true;
    }).finally(() => { item.read = null; });
    await item.read;
    return item.values;
  }
  function flush(project, section) {
    const item = entry(project), write = item.writes.get(section);
    if (!project || !write?.timer) return write?.pending;
    clearTimeout(write.timer);
    write.timer = null;
    const body = JSON.stringify(item.values[section]);
    write.pending = (write.pending || Promise.resolve()).catch(() => {}).then(() =>
      api(endpoint(project) + '/' + section, {method: 'PUT', body, keepalive: body.length < 16000}));
    return write.pending;
  }
  function save(project, section, value) {
    const item = entry(project);
    item.values[section] = {...value};
    if (!project) return;
    const write = item.writes.get(section) || {};
    clearTimeout(write.timer);
    write.timer = setTimeout(() => flush(project, section)?.catch(() => {}), delay);
    item.writes.set(section, write);
  }
  return {load, save, flush};
}

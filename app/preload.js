// The only bridge between the window and the desktop: where the engine is, the
// folder and file pickers, and opening a folder in Explorer.
const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('host', {
  config: () => ipcRenderer.invoke('config'),
  pickFolder: (title) => ipcRenderer.invoke('pick-folder', title),
  pickFile: (opts) => ipcRenderer.invoke('pick-file', opts),
  openFolder: (target) => ipcRenderer.invoke('open-folder', target),
  // Updates of the app itself: 'get', 'check', 'download', 'install', 'auto-on', 'auto-off'.
  update: (action) => ipcRenderer.invoke('update', action),
  onUpdate: (fn) => ipcRenderer.on('update-state', (_e, state) => fn(state)),
});

// The only bridge between the window and the desktop: where the engine is, the
// folder picker, and opening a folder in Explorer.
const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('host', {
  config: () => ipcRenderer.invoke('config'),
  pickFolder: (title) => ipcRenderer.invoke('pick-folder', title),
  openFolder: (target) => ipcRenderer.invoke('open-folder', target),
});

'use strict'

/**
 * 宜小智工作台 — desktop shell.
 *
 * What it does, in order, and why each step exists:
 *
 * 1. one instance only         — a second copy would fight over the data dir;
 * 2. data lives in %LOCALAPPDATA% — the install directory is replaced on every
 *    update, and the students' projects must survive that;
 * 3. the backend picks its own port — 8000 is often taken, and "port in use"
 *    looks exactly like "the app is broken";
 * 4. wait for /api/ping before showing the window — a white screen followed by
 *    an error 3 seconds later is the worst possible first impression;
 * 5. allow the microphone for the local origin — voice input is a core feature
 *    and Electron denies getUserMedia by default.
 */

const electron = require('electron')

// Running the file with plain Node (for example with ELECTRON_RUN_AS_NODE=1 set
// by some shells) yields an object without `app`. Say so plainly instead of
// failing on `app.requestSingleInstanceLock` a hundred lines later.
if (!electron.app) {
  console.error('[yxz] 这不是 Electron 运行时：请用 electron.exe 启动，或检查 ELECTRON_RUN_AS_NODE 是否被设置。')
  process.exit(1)
}

const { app, BrowserWindow, dialog, Menu, shell, session } = electron

// 回复要「开口说话」：Chromium 默认要用户手势才允许播放音频，
// 这是展台/工作台场景，锁屏一开就该出声，所以放开自动播放策略。
app.commandLine.appendSwitch('autoplay-policy', 'no-user-gesture-required')
const { spawn } = require('node:child_process')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')

const IS_DEV = process.env.YXZ_DEV === '1'

const HOST = '127.0.0.1'
const nodeCrypto = require('node:crypto')
// 本地 API 的一次性 token：每次启动随机生成（YXZ_API_TOKEN 环境变量仅用于调试/验收时固定值）
const apiToken = (process.env.YXZ_API_TOKEN || '').trim() || nodeCrypto.randomBytes(24).toString('hex')

const dataDir = path.join(process.env.LOCALAPPDATA || path.join(os.homedir(), 'AppData', 'Local'), 'YXZ', 'data')

/**
 * Marker for "this machine needs software rendering".
 *
 * Persisted on purpose: the relaunch argument list is not reliable (a shortcut,
 * an auto-start entry or Explorer can drop it), and a relaunch loop on a machine
 * with a broken GPU driver spawns a backend per attempt -- 73 of them were
 * observed once.  A file cannot be lost that way.
 */
const softwareRenderingMarker = path.join(dataDir, 'software-rendering.flag')

function softwareRenderingRequired() {
  if (process.argv.includes('--disable-gpu'))
    return true
  try {
    return fs.existsSync(softwareRenderingMarker)
  }
  catch {
    return false
  }
}

if (softwareRenderingRequired())
  app.disableHardwareAcceleration()

/** Where the packaged resources live vs. the source checkout. */
const paths = {
  resources: IS_DEV ? path.join(__dirname, '..') : process.resourcesPath,
  get backendExe() {
    return path.join(this.resources, 'backend', 'yxz-backend.exe')
  },
  get webDir() {
    return IS_DEV
      ? path.join(__dirname, '..', 'airi', 'apps', 'stage-web', 'dist')
      : path.join(this.resources, 'web')
  },
  get presetsDir() {
    return IS_DEV
      ? path.join(__dirname, '..', 'presets')
      : path.join(this.resources, 'presets')
  },
}

/**
 * 窗口/任务栏图标。
 *
 * NOTICE: 这个包用 `signAndEditExecutable: false`（本机没有权限创建符号链接，
 * winCodeSign 解包会失败），所以 exe 里嵌不进图标，任务栏会显示 Electron 默认图标。
 * 只能在运行时把图标交给 BrowserWindow，因此 icon.ico 随 resources 一起发布。
 */
function resolveWindowIcon() {
  const candidates = [
    path.join(paths.resources, 'icon.ico'),
    path.join(__dirname, 'build', 'icon.ico'),
  ]
  for (const candidate of candidates) {
    try {
      if (fs.existsSync(candidate))
        return candidate
    }
    catch {}
  }
  return undefined
}

let backendProcess = null
let backendPort = 0
let mainWindow = null
let shuttingDown = false
let restarts = 0

function log(...args) {
  const line = args.map(value => (typeof value === 'string' ? value : JSON.stringify(value))).join(' ')
  console.log('[yxz]', line)
  // 打包版是双击启动的，没有控制台可看 —— 后端日志（出图耗时、语音、3D 进度）
  // 必须落到磁盘才能事后排查。超过 2MB 轮转一次。
  try {
    const dir = path.join(app.getPath('userData'), 'logs')
    fs.mkdirSync(dir, { recursive: true })
    const file = path.join(dir, 'app.log')
    try {
      if (fs.statSync(file).size > 2 * 1024 * 1024)
        fs.renameSync(file, `${file}.1`)
    }
    catch {}
    fs.appendFileSync(file, `${new Date().toISOString()} [yxz] ${line}\n`)
  }
  catch {}
}

/** Resolve the command that starts the backend, packaged or from source. */
function backendCommand() {
  if (fs.existsSync(paths.backendExe))
    return { command: paths.backendExe, args: [], cwd: path.dirname(paths.backendExe) }

  const venvPython = path.join(__dirname, '..', 'cartoon-print-studio', 'ai', 'forge-webui', 'venv', 'Scripts', 'python.exe')
  const python = fs.existsSync(venvPython) ? venvPython : 'python'
  const script = path.join(__dirname, '..', 'cartoon-print-studio', 'backend', 'server.py')
  if (!fs.existsSync(script)) {
    dialog.showErrorBox('找不到后端', `既没有 ${paths.backendExe}，也没有 ${script}`)
    app.quit()
    return null
  }
  return { command: python, args: [script], cwd: path.dirname(script) }
}

function startBackend() {
  const resolved = backendCommand()
  if (!resolved)
    return

  fs.mkdirSync(dataDir, { recursive: true })

  const env = {
    ...process.env,
    CARTOON_DATA_DIR: dataDir,
    CARTOON_FRONTEND_DIR: paths.webDir,
    CARTOON_ROOT: paths.resources,
    YXZ_KEYS_FILE: path.join(dataDir, 'keys.txt'),
    YXZ_API_TOKEN: apiToken,
    YXZ_PORT: '0',
    PYTHONUTF8: '1',
    PYTHONIOENCODING: 'utf-8',
  }
  if (fs.existsSync(paths.presetsDir))
    env.YXZ_PRESETS_DIR = paths.presetsDir

  // Bundled small recognises the full sentence. Base supports fast input
  // and existing voice packs. Never fetch a model on a classroom PC.
  const bundledAsrDir = path.join(paths.resources, 'models', 'asr')
  const voicePackAsrDir = path.join(path.dirname(dataDir), 'voice-pack', 'asr')
  const asrModelDir = fs.existsSync(path.join(bundledAsrDir, 'faster-whisper-base'))
    ? bundledAsrDir
    : voicePackAsrDir
  env.YXZ_ASR_MODEL = fs.existsSync(path.join(asrModelDir, 'faster-whisper-small', 'model.bin')) ? 'small' : 'base'
  env.YXZ_ASR_FAST_MODEL = 'base'
  env.YXZ_ASR_ALLOW_DOWNLOAD = '0'
  if (fs.existsSync(path.join(asrModelDir, 'faster-whisper-base')))
    env.YXZ_ASR_MODEL_DIR = asrModelDir

  log('starting backend:', resolved.command, resolved.args.join(' '))
  backendProcess = spawn(resolved.command, resolved.args, {
    cwd: resolved.cwd,
    env,
    windowsHide: true,
    stdio: ['ignore', 'pipe', 'pipe'],
  })

  const onChunk = (chunk) => {
    const text = chunk.toString('utf8')
    for (const line of text.split(/\r?\n/)) {
      if (!line.trim())
        continue
      log(line.trim())
      const match = /^YXZ_BACKEND_PORT=(\d+)$/.exec(line.trim())
      if (match)
        backendPort = Number(match[1])
    }
  }
  backendProcess.stdout.on('data', onChunk)
  backendProcess.stderr.on('data', onChunk)

  backendProcess.on('exit', (code) => {
    backendProcess = null
    if (shuttingDown)
      return
    log('backend exited with', code)
    if (restarts < 2) {
      restarts += 1
      log('restarting backend', restarts)
      setTimeout(startBackend, 800)
      return
    }
    dialog.showErrorBox('后端已停止', `宜小智的服务进程退出（代码 ${code}）。\n请重新启动应用；如果反复出现，把这份日志发给我们。`)
  })
}

function stopBackend() {
  shuttingDown = true
  if (!backendProcess)
    return
  try {
    // /T kills the whole tree: the backend may have spawned a worker child.
    spawn('taskkill', ['/pid', String(backendProcess.pid), '/T', '/F'], { windowsHide: true })
  }
  catch {
    backendProcess.kill()
  }
  backendProcess = null
}

async function waitForBackend(timeoutMs = 60000) {
  const started = Date.now()
  while (Date.now() - started < timeoutMs) {
    if (backendPort) {
      try {
        const response = await fetch(`http://${HOST}:${backendPort}/api/ping`, {
        headers: { 'X-YXZ-Token': apiToken },
        signal: AbortSignal.timeout(2000),
      })
        if (response.ok)
          return backendPort
      }
      catch {
        // not up yet
      }
    }
    await new Promise(resolve => setTimeout(resolve, 400))
  }
  return 0
}

function allowMediaFromLocalOrigin(ses) {
  const origin = `http://${HOST}:${backendPort}`
  function local(url) {
    try { return new URL(url).origin === origin }
    catch { return false }
  }
  ses.setPermissionRequestHandler((webContents, permission, callback, details) => {
    callback(permission === 'media' && local(webContents?.getURL()) && local(details.requestingUrl))
  })
  ses.setPermissionCheckHandler((webContents, permission, requestingOrigin) =>
    permission === 'media' && local(webContents?.getURL()) && local(requestingOrigin))
}

/**
 * Bad GPU drivers crash Electron's GPU process in a loop, and the window then
 * renders nothing at all.  After two crashes, relaunch once in software mode
 * (SwiftShader): the 3D preview gets slower, but the app opens.
 */
let gpuCrashes = 0
const SOFTWARE_MODE_FLAG = '--yxz-software-rendering'

function handleGpuCrash(details) {
  if (details.type !== 'GPU' || shuttingDown || softwareRenderingRequired())
    return
  gpuCrashes += 1
  if (gpuCrashes < 2)
    return

  // Write the marker before relaunching: if the relaunch itself dies, the next
  // manual start still comes up in software mode instead of looping forever.
  try {
    fs.mkdirSync(dataDir, { recursive: true })
    fs.writeFileSync(softwareRenderingMarker, new Date().toISOString(), 'utf8')
  }
  catch (error) {
    log('could not write the software-rendering marker:', error.message)
  }

  log('GPU crashed repeatedly; restarting in software rendering mode')
  shuttingDown = true
  stopBackend()
  app.relaunch({ args: [...process.argv.slice(1), '--disable-gpu'] })
  app.exit(0)
}

async function installVoicePack() {
  const picked = await dialog.showOpenDialog(mainWindow, {
    title: '选择语音包（Yixiaozhi-VoicePack.zip）',
    filters: [{ name: '语音包', extensions: ['zip'] }],
    properties: ['openFile'],
  })
  if (picked.canceled || !picked.filePaths || !picked.filePaths.length)
    return
  const port = backendPort || await waitForBackend()
  if (!port) {
    dialog.showErrorBox('语音包安装失败', '后端还没就绪，请稍后重试。')
    return
  }
  try {
    const response = await fetch(`http://${HOST}:${port}/api/asr/pack/install`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-YXZ-Token': apiToken },
      body: JSON.stringify({ path: picked.filePaths[0] }),
      signal: AbortSignal.timeout(180000),
    })
    const body = await response.json().catch(() => ({}))
    if (!response.ok)
      throw new Error(body.detail || `HTTP ${response.status}`)
    await dialog.showMessageBox(mainWindow, {
      type: 'info',
      message: '语音包已安装',
      detail: '本地语音识别已启用（无需重启）。首次识别需要几秒加载模型。',
    })
  }
  catch (err) {
    dialog.showErrorBox('语音包安装失败', String((err && err.message) || err))
  }
}

function buildMenu() {
  const template = [
    {
      label: '应用',
      submenu: [
        { label: '重新加载', accelerator: 'CmdOrCtrl+R', click: () => mainWindow?.reload() },
        { label: '打开数据目录', click: () => shell.openPath(dataDir) },
        { label: '安装语音包…', click: () => void installVoicePack() },
        { type: 'separator' },
        { label: '退出', accelerator: 'Alt+F4', click: () => app.quit() },
      ],
    },
    {
      label: '视图',
      submenu: [
        { role: 'toggleDevTools', label: '开发者工具' },
        { role: 'resetZoom', label: '实际大小' },
        { role: 'zoomIn', label: '放大' },
        { role: 'zoomOut', label: '缩小' },
        { role: 'togglefullscreen', label: '全屏' },
      ],
    },
  ]
  Menu.setApplicationMenu(Menu.buildFromTemplate(template))
}

async function createWindow() {
  const port = await waitForBackend()
  if (!port) {
    dialog.showErrorBox(
      '服务没有启动',
      `等了 60 秒后端仍未就绪。\n\n数据目录：${dataDir}\n请重试；若仍失败，请把 %LOCALAPPDATA%\\YXZ 下的日志发给我们。`,
    )
    app.quit()
    return
  }

  // 渲染进程发往后端的每个请求都注入 token（fetch / EventSource / img 全部覆盖）。
  // 在创建窗口之前注册，保证首屏资源也带上。
  session.defaultSession.webRequest.onBeforeSendHeaders(
    { urls: [`http://${HOST}:${port}/*`] },
    (details, callback) => {
      details.requestHeaders['X-YXZ-Token'] = apiToken
      callback({ requestHeaders: details.requestHeaders })
    },
  )

  mainWindow = new BrowserWindow({
    width: 1440,
    height: 900,
    minWidth: 1024,
    minHeight: 640,
    title: '宜小智',
    icon: resolveWindowIcon(),
    backgroundColor: '#f0f5fd',
    autoHideMenuBar: true,
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  })

  allowMediaFromLocalOrigin(session.defaultSession)

  // A crashed renderer or GPU process must not leave a dead grey window.
  mainWindow.webContents.on('render-process-gone', (_event, details) => {
    log('renderer gone:', details.reason)
    if (!shuttingDown)
      setTimeout(() => loadWithRetry(), 500)
  })
  app.on('child-process-gone', (_event, details) => {
    log('child process gone:', details.type, details.reason)
    handleGpuCrash(details)
  })

  mainWindow.on('closed', () => { mainWindow = null })
  await loadWithRetry()
}

/**
 * Load the app, retrying twice, and show a readable page if it never loads.
 *
 * The GPU process can die on machines with a flaky driver (observed here as
 * `GPU process exited unexpectedly: exit_code=34`), and a rejected promise in
 * `loadURL` otherwise surfaces as an empty window with no explanation.
 */
async function loadWithRetry() {
  const url = `http://${HOST}:${backendPort}/`
  for (let attempt = 1; attempt <= 3; attempt += 1) {
    try {
      await mainWindow.loadURL(url)
      return
    }
    catch (error) {
      log(`load attempt ${attempt} failed:`, error.message)
      await new Promise(resolve => setTimeout(resolve, 700))
    }
  }

  const html = `<!doctype html><meta charset="utf-8"><title>宜小智工作台</title>
<body style="margin:0;display:flex;align-items:center;justify-content:center;height:100vh;
background:#0b1220;color:#e2e8f0;font:15px/1.7 system-ui,'Microsoft YaHei',sans-serif">
<div style="text-align:center;max-width:520px">
<div style="font-size:20px;font-weight:600;margin-bottom:10px">界面没有加载出来</div>
<div style="color:#94a3b8">后端在 ${HOST}:${backendPort} 上已经就绪，但窗口没能显示页面。</div>
<div style="color:#94a3b8;margin-top:6px">数据目录：${dataDir}</div>
<div style="color:#64748b;font-size:12px;margin-top:14px">可以按 Ctrl+R 重试，或退出后重新打开应用。</div>
</div></body>`
  await mainWindow.loadURL(`data:text/html;charset=utf-8,${encodeURIComponent(html)}`)
}

if (!app.requestSingleInstanceLock()) {
  app.quit()
}
else {
  app.on('second-instance', () => {
    if (mainWindow) {
      if (mainWindow.isMinimized())
        mainWindow.restore()
      mainWindow.focus()
    }
  })

  app.whenReady().then(async () => {
    buildMenu()
    startBackend()
    await createWindow()
  })

  app.on('window-all-closed', () => {
    stopBackend()
    app.quit()
  })

  app.on('before-quit', stopBackend)
  process.on('exit', stopBackend)
}

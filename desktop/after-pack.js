/**
 * electron-builder afterPack：把宜小智图标和版本信息写进 exe。
 *
 * 为什么需要这一步：本包用 `signAndEditExecutable: false`（这台机器没有创建符号
 * 链接的权限，electron-builder 解 winCodeSign 时会失败），而这个开关会连带跳过
 * rcedit 改写 exe 资源 —— 结果就是安装包里 宜小智.exe 顶着 **Electron 默认图标**，
 * 桌面快捷方式和任务栏自然也是那个蓝色原子。
 *
 * 修法：自己把 rcedit 跑一遍。afterPack 在 NSIS 打包之前执行，所以装出来的
 * exe 和快捷方式都会带上正确的图标。
 */
const { execFileSync } = require('node:child_process')
const fs = require('node:fs')
const path = require('node:path')

module.exports = async function afterPack(context) {
  if (context.electronPlatformName !== 'win32')
    return

  const appInfo = context.packager.appInfo
  const exeName = `${appInfo.productFilename}.exe`
  const exePath = path.join(context.appOutDir, exeName)
  const iconPath = path.join(__dirname, 'build', 'icon.ico')
  const rceditPath = require.resolve('rcedit/bin/rcedit-x64.exe')

  for (const required of [exePath, iconPath, rceditPath]) {
    if (!fs.existsSync(required))
      throw new Error(`afterPack 缺少文件：${required}`)
  }

  const before = fs.statSync(exePath).mtimeMs

  execFileSync(rceditPath, [
    exePath,
    '--set-icon', iconPath,
    '--set-file-version', appInfo.version,
    '--set-product-version', appInfo.version,
    '--set-version-string', 'FileDescription', '宜小智',
    '--set-version-string', 'ProductName', '宜小智',
    '--set-version-string', 'CompanyName', 'YCSL',
    '--set-version-string', 'LegalCopyright', 'YCSL',
    '--set-version-string', 'OriginalFilename', exeName,
  ], { stdio: 'inherit' })

  const after = fs.statSync(exePath).mtimeMs
  if (after === before)
    throw new Error('afterPack: rcedit 没有改动 exe，图标可能没写进去')

  console.log(`  • 已写入应用图标与版本信息 → ${exeName}`)
}

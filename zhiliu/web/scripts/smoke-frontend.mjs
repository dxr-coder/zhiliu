/**
 * 前端缺口冒烟（真后端 Java 8081 + Python 8000 + vite 5173）
 * 覆盖：登录 → 工单「详情→」→ 员工端 3 新 Tab → 管理端 3 新 Tab + 公告按钮 → 链路监控
 * 账号：dxr/123456（Java roles=[employee,admin]，Python role_name=admin）
 * 注意：Office 挂载默认员工端（clamp 只纠不可用端），管理端需手动切换
 */
import { chromium } from 'playwright'
import fs from 'node:fs'

const BASE = 'http://localhost:5173'
const SHOTS = 'shots/smoke-frontend'
fs.mkdirSync(SHOTS, { recursive: true })

const results = []
const ok = (name, pass, extra = '') => {
  results.push({ name, pass, extra })
  console.log(`${pass ? 'PASS' : 'FAIL'}  ${name}${extra ? '  → ' + extra : ''}`)
}

const browser = await chromium.launch()
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } })
const pageErrors = []
page.on('pageerror', (e) => pageErrors.push(String(e).slice(0, 200)))

const clickTab = async (label) => {
  await page.locator('nav button', { hasText: label }).first().click()
  await page.waitForTimeout(1000)
}
const visible = async (...texts) => {
  for (const t of texts) {
    if (await page.getByText(t, { exact: false }).first().count()) return true
  }
  return false
}

try {
  // ── 登录 ──
  await page.goto(`${BASE}/login`)
  await page.fill('input[placeholder="请输入用户名"]', 'dxr')
  await page.fill('input[placeholder="请输入密码"]', '123456')
  await page.click('button[type="submit"]')
  await page.waitForURL('**/chat', { timeout: 15000 })
  ok('登录跳转 /chat', true)

  // ── 工作台（默认员工端）：工单 Tab → 详情 → ──
  await page.goto(`${BASE}/office`)
  await page.waitForTimeout(1800)
  await clickTab('工单')
  const detailBtn = page.locator('button:has-text("详情 →")').first()
  if (await detailBtn.count()) {
    await detailBtn.click()
    await page.waitForURL('**/tickets/**', { timeout: 8000 })
    await page.waitForTimeout(1200)
    const timeline = await visible('处理时间线')
    const ticketNo = (await page.locator('.font-mono').first().textContent().catch(() => '')).trim()
    ok('工单详情页（时间线）', timeline, `ticketNo=${ticketNo}`)
    await page.screenshot({ path: `${SHOTS}/ticket-detail.png`, fullPage: true })
  } else ok('工单行有详情入口', false)

  // ── 员工端 3 个新 Tab ──
  await page.goto(`${BASE}/office`)
  await page.waitForTimeout(1500)

  await clickTab('服务目录')
  const cards = await page.locator('button:has-text("去办理")').count()
  ok('员工·服务目录卡片', cards > 0, `cards=${cards}`)

  await clickTab('访客')
  ok('员工·访客 Tab', await visible('登记访客', '访客列表'))

  await clickTab('值班')
  ok('员工·值班 Tab', await visible('今日值班', '每日打卡', '打卡上班'))

  await page.screenshot({ path: `${SHOTS}/office-employee.png`, fullPage: true })

  // ── 管理端 3 个新 Tab + 公告发布按钮 ──
  await page.locator('button', { hasText: '管理端' }).first().click()
  await page.waitForTimeout(800)

  await clickTab('变更')
  ok('管理·变更 Tab', await visible('ITIL 变更', '提交变更'))

  await clickTab('问题')
  ok('管理·问题 Tab', await visible('已知错误', '问题单', '创建'))

  await clickTab('盘点')
  ok('管理·盘点 Tab', await visible('盘点任务', '确认盘点'))

  await clickTab('通知')
  const publishBtn = await page.locator('button:has-text("发布公告")').count()
  ok('管理·通知 + 发布公告按钮', publishBtn > 0, `btn=${publishBtn}`)
  await page.screenshot({ path: `${SHOTS}/office-admin.png`, fullPage: true })

  // ── 链路监控 /admin/traces ──
  await page.goto(`${BASE}/admin/traces`)
  await page.waitForTimeout(1500)
  const rows = await page.locator('table tbody tr').count()
  ok('链路监控列表', rows > 0, `rows=${rows}`)
  if (rows > 0) {
    await page.locator('table tbody tr').first().click()
    await page.waitForTimeout(900)
    const detailPanel = await visible('链路详情')
    ok('链路详情面板', detailPanel)
  }
  await page.screenshot({ path: `${SHOTS}/traces.png`, fullPage: true })

  ok('无未捕获页面错误', pageErrors.length === 0, pageErrors.join(' | ') || 'clean')
} catch (e) {
  ok('脚本执行', false, String(e).slice(0, 300))
  await page.screenshot({ path: `${SHOTS}/failure.png`, fullPage: true }).catch(() => {})
} finally {
  await browser.close()
}

const pass = results.filter((r) => r.pass).length
console.log(`\n== ${pass}/${results.length} passed ==`)
process.exit(pass === results.length ? 0 : 1)

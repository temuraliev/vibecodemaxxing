// Called only by collect.py in a new private directory with an empty browser profile.
const fs = require('node:fs')
const { chromium } = require(process.argv[2])
const { steps, devices, origin, renderScale = 1 } = JSON.parse(fs.readFileSync(0, 'utf8'))

async function visibleText(locator) {
  if (!await locator.count()) return null
  return locator.evaluate(el => {
    if (!el.checkVisibility({ opacityProperty: true, visibilityProperty: true })) return null
    // Container visibility alone does not mean the user can see the text.
    const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT)
    const range = document.createRange()
    let seen = false
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      if (!node.data.trim()) continue
      const owner = node.parentElement
      if (!owner.checkVisibility({ opacityProperty: true, visibilityProperty: true })) return null
      if (/^rgba\(.*,\s*0\)$/.test(getComputedStyle(owner).webkitTextFillColor)) return null
      range.selectNodeContents(node)
      for (const box of range.getClientRects()) {
        if (!box.height || !box.width || box.top < 0 || box.left < 0 ||
            box.bottom > innerHeight || box.right > innerWidth) return null
        const hit = document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2)
        if (!owner.contains(hit)) return null
        seen = true
      }
    }
    if (!seen) return null
    return el.innerText.trim()
  })
}

async function observe(browser, step, device, width, height, index) {
  const mobile = device === 'mobile'
  const context = await browser.newContext({
    viewport: { width, height }, deviceScaleFactor: 1, hasTouch: mobile, isMobile: mobile,
    offline: !origin, acceptDownloads: false, serviceWorkers: 'block'
  })
  let issue = ''
  const allowed = origin && new URL(origin).origin
  try {
    await context.route('**/*', async route => {
      if (allowed && new URL(route.request().url()).origin === allowed) {
        const response = await route.fetch({ maxRedirects: 0, timeout: 6000 })
        if (response.status() < 300 || response.status() >= 400) return route.fulfill({ response })
      }
      issue = 'unexpected network request'
      return route.abort()
    })
    await context.routeWebSocket('**/*', socket => socket.close())
    const page = await context.newPage()
    page.setDefaultTimeout(Math.ceil(3500 * renderScale))
    context.on('page', popup => { issue = 'unexpected popup'; void popup.close() })
    page.on('pageerror', () => { issue = 'page error' })
    page.on('response', r => { if (r.status() >= 400) issue = 'HTTP ' + r.status() })
    if (origin) {
      await page.goto(allowed + step.page, { waitUntil: 'domcontentloaded' })
    } else {
      await page.setContent(step.html)
    }

    const button = page.locator(step.click)
    const result = page.locator(step.result)
    await button.waitFor({ state: 'visible' })
    if (!await button.isEnabled()) throw Error('disabled action')
    await button.scrollIntoViewIfNeeded()
    if (!await button.evaluate(el => el.checkVisibility({ opacityProperty: true, visibilityProperty: true }))) {
      throw Error('invisible action')
    }
    const before = await visibleText(result)
    if (before === step.expected) throw Error('expected result already visible')
    if (mobile) await button.tap()
    else await button.click()

    const until = Date.now() + 2200
    while (await visibleText(result) !== step.expected) {
      if (Date.now() > until) throw Error('expected visible change not observed')
      await page.waitForTimeout(50)
    }
    const shot = device + '-' + index + '.png'
    await page.screenshot({ path: shot, scale: 'css' })
    const observed = await visibleText(result)
    if (observed !== step.expected) throw Error('unstable observed result')
    if (origin ? new URL(page.url()).origin !== allowed : page.url() !== 'about:blank') {
      throw Error('unexpected navigation')
    }
    if (issue) throw Error(issue)
    return { device, shot, before, observed }
  } finally {
    await context.close()
  }
}

async function main() {
  const browser = await chromium.launch({
    executablePath: process.argv[3], headless: true, chromiumSandbox: true, timeout: Math.ceil(10000 * renderScale),
    args: ['--disable-background-networking', '--host-resolver-rules=MAP * ~NOTFOUND']
  })
  const results = []
  try {
    for (const [i, step] of steps.entries()) {
      for (const [device, [width, height]] of Object.entries(devices)) {
        try {
          results.push(await observe(browser, step, device, width, height, i))
        } catch (error) {
          throw Error([step.screen, step.action, device, error.message.split('\n')[0]].join(' '))
        }
      }
    }
  } finally {
    await browser.close()
  }
  return results
}

main().then(result => console.log(JSON.stringify(result))).catch(error => {
  const missing = error.message.match(/error while loading shared libraries: ([\w.+-]{1,120}):/)
  let summary = error.message.split('\n')[0]
  if (missing) summary = 'Chrome needs system library ' + missing[1]
  else if (/No usable sandbox|sandboxing failed|Failed to move to new namespace/i.test(error.message)) {
    summary = 'Chrome sandbox unavailable. Use a host that supports sandboxed Chromium'
  }
  console.log(JSON.stringify(summary))
  process.exitCode = 2
})

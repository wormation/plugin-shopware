// Take the screenshots for docs/images. Run bench/examples.py first.
//   node bench/screenshots.mjs
import { createRequire } from 'node:module'
import { fileURLToPath } from 'node:url'
import fs from 'node:fs'

const root = fileURLToPath(new URL('..', import.meta.url))
const require = createRequire(fileURLToPath(new URL('../../../wormation/admin-ui/package.json', import.meta.url)))
const { chromium } = require('@playwright/test')
const env = Object.fromEntries(
  fs.readFileSync(root + 'bench/.state/env', 'utf8').trim().split('\n').map((line) => line.split(/=(.*)/s).slice(0, 2)),
)
const url = 'http://127.0.0.1:18494'
const browser = await chromium.launch()
for (const theme of ['light', 'dark']) {
  const context = await browser.newContext({ viewport: { width: 1600, height: 1000 }, colorScheme: theme })
  const page = await context.newPage()
  const shot = (name) => page.screenshot({ path: `${root}docs/images/${name}-${theme}.png` })
  await page.goto(url)
  await page.locator('input[type=email], input[name=email]').first().fill(env.WORMATION_BOOTSTRAP_ADMIN_EMAIL)
  await page.locator('input[type=password]').first().fill(env.WORMATION_BOOTSTRAP_ADMIN_PASSWORD)
  await page.keyboard.press('Enter')
  await page.getByText('New flow').first().waitFor()

  const open = async (flow, node) => {
    await page.goto(url + '/flows')
    await page.getByText(flow).first().click()
    await page.getByText(node).first().dblclick()
    await page.getByText('Operation').first().waitFor()
    await page.waitForTimeout(1500)
  }
  await open('Shopware · Ship paid orders', 'Mark as shipped')
  await shot('ship-orders')

  // The product picker of the update step.
  await open('Shopware · Update stock', 'Write the stock')
  await page.getByRole('button', { name: 'Expand' }).or(page.locator('button[aria-label*="xpand"]')).first().click()
  await page.waitForTimeout(1500)
  await shot('update-stock')
  await context.close()
}
await browser.close()

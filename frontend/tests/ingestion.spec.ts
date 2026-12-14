import {expect, test} from '@playwright/test'

test.skip(process.env.INGEST_E2E !== '1', 'Requires the isolated, writable ingestion test stack')

test('validate CSV, reveal batch progress, and prefill a scoped follow-up', async ({page}) => {
  await page.goto('/')
  await page.getByRole('button', {name: '华东 east'}).click()
  await page.getByLabel('密码', {exact: true}).fill(process.env.DEMO_EAST_PASSWORD || 'demo-east-local')
  await page.getByRole('button', {name: '登录', exact: true}).click()
  await expect(page.getByText('华东大区只读', {exact: true})).toBeVisible()
  await expect(page.getByRole('tab', {name: '数据接入中心'})).toHaveCount(0)
  await page.getByRole('button', {name: '退出登录'}).click()

  await page.getByRole('button', {name: '总部 hq'}).click()
  await page.getByLabel('密码', {exact: true}).fill(process.env.DEMO_HQ_PASSWORD || 'demo-hq-local')
  await page.getByRole('button', {name: '登录', exact: true}).click()
  await page.getByRole('tab', {name: '数据接入中心'}).click()
  await expect(page.getByRole('heading', {name: '数据水位'})).toBeVisible()
  await expect(page.getByRole('link', {name: '商品 SKU'})).toHaveAttribute('href', /dim_sku\.csv$/)
  await page.getByLabel('选择 CSV 文件').setInputFiles({
    name: 'dim_sku.csv',
    mimeType: 'text/csv',
    buffer: Buffer.from('sku_id,sku_name,category,brand\n-1,验收样品,家居,验收\n'),
  })
  await page.getByRole('button', {name: '预校验'}).click()
  await expect(page.getByRole('alert')).toContainText('第 2 行 · sku_id')
  await expect(page.getByRole('button', {name: '提交批次'})).toBeDisabled()

  const committed = page.waitForResponse(response => response.url().endsWith('/ingest/simulate'))
  await page.getByRole('button', {name: '导入模拟增量'}).click()
  const response = await committed
  expect(response.status()).toBe(201)
  const data = await response.json()
  const batch = page.getByRole('listitem').filter({hasText: '#' + data.revision + ' · 模拟增量'})
  await expect(batch).toContainText('召回就绪', {timeout: 30000})
  await batch.getByRole('button', {name: '在 Copilot 中查询新店铺'}).click()
  await expect(page.getByRole('tab', {name: '经营分析 Copilot'})).toHaveAttribute('aria-selected', 'true')
  await expect(page.getByLabel('分析问题')).toHaveValue('本月' + data.summary.store_name + '净 GMV')
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
    (await page.viewportSize())!.width,
  )
})

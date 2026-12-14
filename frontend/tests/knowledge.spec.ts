import {expect, test} from '@playwright/test'

for (const outcome of ['ready', 'failed'] as const) {
  test(`updates the queued notice when a release is ${outcome}`, async ({page}) => {
    const root = '/api/v1/admin/knowledge'
    const releaseId = 'release_under_test'
    const failure = '向量索引验证失败'
    let status: 'queued' | 'ready' | 'failed' | undefined
    let active = false
    const dashboardPeriod = {start: '2026-11-01', end: '2026-12-01'}
    await page.route('**/api/v1/auth/login', route => route.fulfill({json: {
      user: 'hq',
      region_ids: [],
      can_ingest: true,
      permissions: ['knowledge:publish'],
      scope: '总部 · 全部大区',
    }}))
    await page.route('**/api/v1/threads', route => route.fulfill({json: {threads: []}}))
    await page.route('**/api/v1/dashboard', route => route.fulfill({json: {
      observed_data_before: '2026-12-14',
      complete_data_before: '2026-12-01',
      period: dashboardPeriod,
      trend_period: dashboardPeriod,
      metrics: [],
      trend: [],
      channels: [],
    }}))
    await page.route('**/api/v1/catalog', route => route.fulfill({json: {
      version: 'test_version',
      tables: [],
      joins: [],
      metrics: [],
      indexes: {
        milvus: {version: 'test_version', collection: 'test_collection'},
        elasticsearch: {document_count: 0, field_count: 0, analyzer: 'IK'},
      },
    }}))
    await page.route('**' + root, route => route.fulfill({json: {
      active_version: active ? releaseId : 'previous_release',
      previous_version: null,
      milvus_collection: 'test_collection',
      metrics: {},
      few_shots: [],
      drafts: [{kind: 'metric', id: 'net_gmv', supplement: '测试草稿'}],
      releases: status ? [{release_id: releaseId, status, actor: 'hq',
        validation: status === 'failed' ? {error: failure} : {}}] : [],
      rollback_available: false,
    }}))
    await page.route('**' + root + '/releases', route => {
      status = 'queued'
      return route.fulfill({status: 202, json: {release_id: releaseId}})
    })

    await page.goto('/')
    await page.getByRole('button', {name: '总部 hq'}).click()
    await page.getByLabel('密码', {exact: true}).fill(process.env.DEMO_HQ_PASSWORD || 'demo-hq-local')
    await page.getByRole('button', {name: '登录', exact: true}).click()
    await page.getByRole('tab', {name: '数仓资产与检索'}).click()

    const panel = page.getByRole('region', {name: '知识发布与 Few-shot 治理'})
    const publish = panel.getByRole('button', {name: '发布新版本'})
    const queued = panel.getByText('发布已排队', {exact: true})
    await publish.click()
    await expect(queued).toBeVisible()
    await expect(publish).toBeDisabled()
    status = outcome

    if (outcome === 'ready') {
      await expect(panel.getByText('已验证', {exact: true})).toBeVisible()
      await expect(queued).toBeVisible()
      active = true
      await expect(panel.getByText(`新版本 ${releaseId} 已构建验证并生效`, {exact: true})).toBeVisible()
    } else {
      await expect(panel.getByRole('alert')).toHaveText(failure)
    }
    await expect(queued).toHaveCount(0)
    await expect(publish).toBeEnabled()
  })
}

test('validate, publish and roll back a knowledge version', async ({page}, info) => {
  test.skip(process.env.KNOWLEDGE_E2E !== '1', 'Requires the writable governance stack')
  test.skip(info.project.name !== 'desktop', 'Both projects would edit the same draft workspace')
  await page.goto('/')
  await page.getByRole('button', {name: '华南 south'}).click()
  await page.getByLabel('密码', {exact: true}).fill(process.env.DEMO_SOUTH_PASSWORD || 'demo-south-local')
  await page.getByRole('button', {name: '登录', exact: true}).click()
  await page.getByRole('tab', {name: '数仓资产与检索'}).click()
  await expect(page.getByRole('heading', {name: '指标定义'})).toBeVisible()
  await expect(page.getByRole('heading', {name: '知识发布与 Few-shot 治理'})).toHaveCount(0)
  await page.getByRole('button', {name: '退出登录'}).click()
  await page.getByRole('button', {name: '总部 hq'}).click()
  await page.getByLabel('密码', {exact: true}).fill(process.env.DEMO_HQ_PASSWORD || 'demo-hq-local')
  await page.getByRole('button', {name: '登录', exact: true}).click()
  await page.getByRole('tab', {name: '数仓资产与检索'}).click()
  const panel = page.getByRole('region', {name: '知识发布与 Few-shot 治理'})
  const before = (await (await page.request.get('/api/v1/admin/knowledge')).json()).active_version
  const id = 'browser_' + Date.now()
  await panel.getByLabel('样例编号').fill(id)
  await panel.getByLabel('样例问题').fill('浏览器验收抽查 ' + id + ' 的订单数')
  await panel.getByLabel('样例 SQL').fill('SELECT buyer_phone FROM fact_order')
  await panel.getByRole('button', {name: '校验并保存草稿'}).click()
  await expect(panel.getByRole('alert')).toContainText('敏感列')
  await panel.getByLabel('样例 SQL').fill(
    "SELECT '合计' AS bucket, COUNT(*) AS value FROM fact_order WHERE paid_date >= :start AND paid_date < :end",
  )
  await panel.getByRole('button', {name: '校验并保存草稿'}).click()
  await expect(panel.getByRole('status').filter({hasText: '只读试跑通过'})).toBeVisible()
  await panel.getByRole('button', {name: '发布新版本'}).click()
  await expect.poll(async () => (await (await page.request.get('/api/v1/admin/knowledge')).json()).active_version,
    {timeout: 45000}).not.toBe(before)
  const current = (await (await page.request.get('/api/v1/admin/knowledge')).json()).active_version
  await expect(panel.getByText(`新版本 ${current} 已构建验证并生效`, {exact: true})).toBeVisible()
  await expect(page.locator('.index-grid')).toContainText(current)
  await page.getByLabel('检索问题').fill('浏览器验收抽查 ' + id + ' 的订单数')
  await page.getByRole('button', {name: '查看召回'}).click()
  await expect(page.getByRole('list', {name: '命中样例'})).toContainText(id)
  page.once('dialog', dialog => dialog.accept())
  await panel.getByRole('button', {name: '回滚上一版本'}).click()
  await expect(page.locator('.index-grid')).toContainText(before)
})

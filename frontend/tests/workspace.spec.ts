import {expect, test} from '@playwright/test'

test('confirms a suggested ROAS query after a profit ROI clarification', async ({page}) => {
  const questions: string[] = []
  let requestCount = 0
  await page.route('**/api/v1/query/stream', async route => {
    requestCount += 1
    questions.push(route.request().postDataJSON().question)
    const requestId = 'clarification-' + requestCount
    const events = requestCount === 1
      ? [
        ['progress', {stage: 'rewrite'}],
        ['clarification', {
          message: '利润 ROI 需要成本口径。要查看投放 ROAS 吗？',
          suggestion: {label: '查看投放 ROAS', question: '2026年11月投放 ROAS'},
        }],
        ['detail', {outcome: 'clarification', intent: null, retrieval: null, sql_source: null,
          sql: null, scan_budget: null, audit: {status: 'not_run', estimated_scan: null}, timings_ms: {}}],
        ['done', {}],
      ]
      : [['done', {}]]
    const body = events.map(([event, data], index) =>
      `event: ${event}\ndata: ${JSON.stringify({request_id: requestId, seq: index + 1, ...data})}\n\n`,
    ).join('')
    await route.fulfill({status: 200, contentType: 'text/event-stream', body})
  })

  await page.goto('/')
  await page.getByRole('button', {name: '华东 east'}).click()
  await page.getByLabel('密码', {exact: true}).fill(process.env.DEMO_EAST_PASSWORD || 'demo-east-local')
  await page.getByRole('button', {name: '登录', exact: true}).click()
  await page.getByLabel('分析问题').fill('2026年11月利润 ROI')
  await page.getByRole('button', {name: '发送', exact: true}).click()

  const turn = page.getByRole('article').first()
  await expect(turn.getByText('利润 ROI 需要成本口径。要查看投放 ROAS 吗？')).toBeVisible()
  await turn.getByRole('button', {name: '查看投放 ROAS'}).click()
  await expect.poll(() => questions).toEqual(['2026年11月利润 ROI', '2026年11月投放 ROAS'])
})

test('confirm deletion of the active analysis and keep it deleted after reload', async ({page}) => {
  await page.goto('/')
  await page.getByRole('button', {name: '华东 east'}).click()
  await page.getByLabel('密码', {exact: true}).fill(process.env.DEMO_EAST_PASSWORD || 'demo-east-local')
  await page.getByRole('button', {name: '登录', exact: true}).click()
  const creating = page.waitForResponse(response =>
    response.url().endsWith('/api/v1/threads') && response.request().method() === 'POST'
  )
  await page.getByRole('button', {name: /核心经营指标 2026年11月逐日净 GMV/}).click()
  const {thread_id: id} = await (await creating).json()
  const saved = page.getByTestId('thread-' + id)
  await expect(saved).toHaveAttribute('aria-current', 'page')
  const remove = saved.locator('..').getByRole('button', {name: /删除会话：2026年11月逐日净 GMV/})
  await expect(remove).toBeEnabled()
  page.once('dialog', dialog => dialog.dismiss())
  await remove.click()
  await expect(saved).toBeVisible()

  const deleted = page.waitForResponse(response =>
    response.url().endsWith('/api/v1/threads/' + id) && response.request().method() === 'DELETE'
  )
  page.once('dialog', dialog => dialog.accept())
  await remove.click()
  expect((await deleted).status()).toBe(204)
  await expect(saved).toHaveCount(0)
  await expect(page.getByRole('heading', {name: '开始经营分析'})).toBeVisible()
  await page.reload()
  await expect(page.getByRole('navigation', {name: '历史分析会话'}).getByText('加载中…')).toHaveCount(0)
  await expect(saved).toHaveCount(0)
})

test('inspect queries, export results and reopen a private analysis', async ({page, context}) => {
  await page.goto('/')
  await page.getByRole('button', {name: '华东 east'}).click()
  await expect(page.getByLabel('账号', {exact: true})).toHaveValue('east')
  await expect(page.getByLabel('密码', {exact: true})).toHaveValue('')
  await page.getByLabel('密码', {exact: true}).fill(process.env.DEMO_EAST_PASSWORD || 'demo-east-local')
  await page.getByRole('button', {name: '登录', exact: true}).click()
  await expect(page.getByText('华东大区只读', {exact: true})).toBeVisible()

  await page.getByRole('button', {name: '业务口径词典'}).click()
  const dictionary = page.getByRole('dialog', {name: '业务口径词典'})
  await expect(dictionary.getByText('30 天退货订单率', {exact: true})).toBeVisible()
  await expect(dictionary.getByText('投放 ROAS', {exact: true})).toBeVisible()
  await dictionary.getByRole('button', {name: '关闭词典'}).click()
  await expect(dictionary).toBeHidden()

  const creating = page.waitForResponse(response =>
    response.url().endsWith('/api/v1/threads') && response.request().method() === 'POST'
  )
  await page.getByRole('button', {name: /核心经营指标 2026年11月逐日净 GMV/}).click()
  const {thread_id: threadId} = await (await creating).json()
  const result = page.getByRole('article').first()
  const audit = result.getByRole('button', {name: /AI 执行轨迹与 SQL 审计/})
  await expect(audit).toContainText('审计通过')
  await expect(result.getByRole('list', {name: '执行步骤'}).getByRole('listitem')).toHaveCount(5)
  await expect(result.getByRole('img', {name: '净 GMV图表'})).toBeVisible()
  await result.getByRole('button', {name: '数据表'}).click()
  await expect(result.getByRole('table').getByRole('row')).toHaveCount(31)

  const downloading = page.waitForEvent('download')
  await result.getByRole('button', {name: '导出 CSV'}).click()
  expect((await downloading).suggestedFilename()).toBe('chatbi-2026-11-01.csv')
  await result.getByRole('button', {name: '图表', exact: true}).click()
  await expect(result.getByRole('img', {name: '净 GMV图表'})).toBeVisible()
  const png = page.waitForEvent('download')
  await result.getByRole('button', {name: '保存图表 PNG'}).click()
  expect((await png).suggestedFilename()).toBe('chatbi-2026-11-01.png')
  await expect(result.getByRole('heading', {name: '经营洞察'})).toBeVisible()
  await expect(audit).toHaveAttribute('aria-expanded', 'true')
  await expect(result.getByText('EXPLAIN 预估扫描')).toBeVisible()
  await expect(result.getByText('SQL 自修复')).toBeVisible()
  await expect(result.getByRole('progressbar', {name: '扫描预算使用量'})).toBeAttached()
  await expect(result.getByText('权限下推')).toBeVisible()
  await expect(result.getByLabel('脱敏 SQL')).toContainText(':scope_region_0')
  await expect(result.getByLabel('脱敏 SQL')).not.toContainText('2026-11-01')
  await context.grantPermissions(['clipboard-read', 'clipboard-write'])
  await result.getByRole('button', {name: '复制 SQL'}).click()
  await expect(result.getByRole('status')).toHaveText('已复制')
  expect(await page.evaluate(() => navigator.clipboard.readText())).toContain(':scope_tenant')

  const nav = page.getByRole('navigation', {name: '历史分析会话'})
  const saved = nav.getByTestId('thread-' + threadId)
  await expect(saved).toHaveText('2026年11月逐日净 GMV')
  await expect(saved).toHaveAttribute('aria-current', 'page')
  await page.getByRole('button', {name: '新建分析'}).click()
  await page.getByRole('button', {name: /自定义多维筛选/}).click()
  const custom = page.getByRole('article').first()
  await expect(custom.getByRole('button', {name: /AI 执行轨迹与 SQL 审计/})).toHaveAttribute('aria-expanded', 'true')
  await expect(custom.getByText('dim_store.channel · 天猫')).toBeVisible()
  await expect(custom.getByText('dim_sku.category · 家居')).toBeVisible()
  await expect(custom.getByText(/Few-shot/)).toBeVisible()

  await page.getByRole('button', {name: '新建分析'}).click()
  await page.getByRole('button', {name: /跨区越权演示/}).click()
  await expect(page.getByText('当前账号无权查看该大区')).toBeVisible()
  const denied = page.getByRole('article').first()
  await expect(denied.getByRole('button', {name: /AI 执行轨迹与 SQL 审计/})).toContainText('已拦截')
  await expect(denied.getByLabel('脱敏 SQL')).toHaveCount(0)

  await saved.click()
  await expect(page.getByRole('article').getByText(/已完成 · 华东/)).toBeVisible()
  await expect(page.getByRole('img', {name: '净 GMV图表'})).toBeVisible()
  await page.reload()
  await saved.click()
  await expect(page.getByRole('article').getByText(/已完成 · 华东/)).toBeVisible()
  await expect(page.getByRole('img', {name: '净 GMV图表'})).toBeVisible()
  await expect(page.getByRole('heading', {name: '2026年11月逐日净 GMV'})).toBeVisible()
  await expect(page.getByLabel('脱敏 SQL')).toBeVisible()
  await page.getByLabel('分析问题').fill('2026年11月支付订单数')
  await page.getByRole('button', {name: '发送', exact: true}).click()
  const total = page.getByRole('article').last()
  await expect(total.getByLabel('指标汇总')).toBeVisible()
  await total.getByRole('button', {name: '数据表'}).click()
  await expect(total.getByRole('table').getByRole('row')).toHaveCount(2)
  const kpiToggle = page.locator('.kpi-strip').getByRole('button', {name: '核心经营指标', exact: true})
  await expect(kpiToggle).toHaveAttribute('aria-expanded', 'false')
  await kpiToggle.click()
  await expect(kpiToggle).toHaveAttribute('aria-expanded', 'true')
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
    (await page.viewportSize())!.width,
  )
})

test('navigate scoped dashboard, Copilot and catalog rankings', async ({page}) => {
  await page.goto('/')
  await page.getByRole('button', {name: '华南 south'}).click()
  await page.getByLabel('密码', {exact: true}).fill(process.env.DEMO_SOUTH_PASSWORD || 'demo-south-local')
  await page.getByRole('button', {name: '登录', exact: true}).click()
  await expect(page.getByText('华南大区只读', {exact: true})).toBeVisible()
  const copilot = page.getByRole('tab', {name: '经营分析 Copilot'})
  const dashboard = page.getByRole('tab', {name: '经营概览大盘'})
  const catalog = page.getByRole('tab', {name: '数仓资产与检索'})
  await expect(copilot).toHaveAttribute('aria-selected', 'true')
  await page.locator('.kpi-strip').getByRole('button', {name: /支付订单数/}).click()
  await expect(page.getByLabel('分析问题')).toHaveValue(/2026-11-01 至 2026-11-30 支付订单数/)

  await dashboard.click()
  await expect(dashboard).toHaveAttribute('aria-selected', 'true')
  await expect(page.getByRole('img', {name: '最近 30 天净 GMV 图表'}).locator('canvas')).toBeVisible()
  await expect(page.getByRole('img', {name: '渠道净 GMV 图表'}).locator('canvas')).toBeVisible()
  await page.getByRole('button', {name: '在 Copilot 中继续追问'}).click()
  await expect(copilot).toHaveAttribute('aria-selected', 'true')
  await expect(page.getByLabel('分析问题')).toHaveValue(/按渠道净 GMV/)

  await catalog.click()
  await expect(page.getByRole('heading', {name: /数仓表/})).toBeVisible()
  await expect(page.locator('.asset-card')).toHaveCount(8)
  await expect(page.getByText('buyer_phone', {exact: true}).first()).toBeVisible()
  await expect(page.getByText('unit_cost', {exact: true}).first()).toBeVisible()
  const orders = page.locator('.asset-card').filter({has: page.getByText('fact_order', {exact: true})})
  await orders.getByText(/字段结构/).click()
  await expect(orders.getByText('订单成功支付的业务日期。', {exact: true})).toBeVisible()
  await page.getByLabel('检索问题').fill('天猫家居类目江南旗舰店与岭南旗舰店净 GMV')
  await page.getByRole('button', {name: '查看召回'}).click()
  await expect(page.getByRole('heading', {name: 'Milvus 语义召回'})).toBeVisible()
  await expect(page.getByRole('region', {name: 'ES IK 枚举命中'})).toContainText('岭南旗舰店')
  await expect(page.getByRole('region', {name: 'ES IK 枚举命中'})).not.toContainText('江南旗舰店')
  await expect(page.getByRole('heading', {name: 'RRF 融合排序'})).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
    (await page.viewportSize())!.width,
  )
})

test('wraps long retrieval version IDs and renders few-shot hits as compact chips', async ({page}) => {
  const version = 'rel_' + 'abcdef0123456789'.repeat(5)
  await page.route('**/api/v1/retrieval/preview', route => route.fulfill({json: {
    milvus: {
      fields: ['dim_store.channel'],
      metrics: ['净 GMV'],
      few_shot_count: 1,
      few_shot_ids: ['category_sales_by_channel'],
      version,
    },
    elasticsearch: [],
    rrf: ['dim_store.channel'],
  }}))

  await page.goto('/')
  await page.getByRole('button', {name: '华东 east'}).click()
  await page.getByLabel('密码', {exact: true}).fill(process.env.DEMO_EAST_PASSWORD || 'demo-east-local')
  await page.getByRole('button', {name: '登录', exact: true}).click()
  await page.getByRole('tab', {name: '数仓资产与检索'}).click()
  await page.getByLabel('检索问题').fill('天猫家居类目净 GMV')
  await page.getByRole('button', {name: '查看召回'}).click()

  const rank = page.getByRole('region', {name: 'Milvus 语义召回'})
  const versionCode = rank.locator('p').filter({hasText: '版本'}).locator('code')
  await expect(versionCode).toHaveText(version)
  const card = await rank.boundingBox()
  const versionBox = await versionCode.boundingBox()
  expect(card).not.toBeNull()
  expect(versionBox).not.toBeNull()
  expect(versionBox!.x + versionBox!.width).toBeLessThanOrEqual(card!.x + card!.width - 6)

  const hits = rank.getByRole('list', {name: '命中样例'})
  await expect(hits).toHaveClass(/tags/)
  const chip = hits.getByText('category_sales_by_channel')
  await expect(chip).toBeVisible()
  await expect(chip).toHaveCSS('font-size', '12px')
  await expect(chip).toHaveCSS('border-radius', '4px')
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
    (await page.viewportSize())!.width,
  )
})

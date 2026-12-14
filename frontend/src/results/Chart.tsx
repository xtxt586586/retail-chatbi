import {useEffect, useRef, type RefObject} from 'react'
import {BarChart, LineChart, PieChart} from 'echarts/charts'
import {GridComponent, LegendComponent, TooltipComponent} from 'echarts/components'
import {graphic, init, use, type EChartsCoreOption} from 'echarts/core'
import {CanvasRenderer} from 'echarts/renderers'

use([BarChart, LineChart, PieChart, GridComponent, LegendComponent, TooltipComponent, CanvasRenderer])

const palette = ['#077d72', '#4275a2', '#ba874a', '#657d55', '#99637d']
const gradient = (start: string, end: string) => new graphic.LinearGradient(0, 0, 0, 1, [
  {offset: 0, color: start}, {offset: 1, color: end},
])

export type ChartOption = EChartsCoreOption & {
  tooltip?: {trigger: string}
  xAxis?: {type: string; data?: string[]; boundaryGap?: boolean; axisLabel?: {formatter?: string}}
  yAxis?: {type: string; axisLabel?: {formatter?: string}}
  series: {type: string; name?: string; data?: unknown[]}[]
}

export function Chart({option, label, image, onSelect}: {
  option: ChartOption
  label: string
  image?: RefObject<(() => string) | null>
  onSelect?: (label: string) => void
}) {
  const surface = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!surface.current) return
    const instance = init(surface.current)
    const pie = option.series?.[0]?.type === 'pie'
    instance.setOption({
      ...option,
      color: palette,
      legend: {bottom: 1, type: 'scroll', icon: 'roundRect', textStyle: {color: '#4d6173'}},
      grid: pie ? undefined : {top: 20, left: 16, right: 18, bottom: 40, containLabel: true},
      tooltip: {
        ...option.tooltip, renderMode: 'richText', confine: true, backgroundColor: '#173044',
        borderWidth: 0, padding: [9, 12], textStyle: {color: '#fff'},
        axisPointer: {type: 'line', lineStyle: {color: '#849eae', type: 'dashed'}},
      },
      xAxis: pie ? undefined : {
        ...option.xAxis, axisTick: {show: false}, axisLine: {lineStyle: {color: '#cddae3'}},
        axisLabel: {color: '#4d6173', hideOverlap: true, ...option.xAxis?.axisLabel},
      },
      yAxis: pie ? undefined : {
        ...option.yAxis, axisLabel: {color: '#4d6173', ...option.yAxis?.axisLabel},
        splitLine: {lineStyle: {type: 'dashed', color: '#e3ebf1'}},
      },
      series: option.series.map(series => {
        if (series.type === 'line') {
          return {...series, smooth: 0.22, showSymbol: false, lineStyle: {width: 2.5},
            areaStyle: {color: gradient('rgba(7,125,114,.30)', 'rgba(7,125,114,.015)')}}
        }
        if (series.type === 'bar') {
          return {...series, barMaxWidth: 44, itemStyle: {borderRadius: [4, 4, 0, 0],
            color: gradient('#276389', '#6d9bb6')}}
        }
        return {...series, center: ['50%', '45%']}
      }),
    })
    if (onSelect) instance.on('click', 'series', (event: {name?: string}) => {
      if (event.name) onSelect(event.name)
    })
    if (image) image.current = () => instance.getDataURL({type: 'png', pixelRatio: 2, backgroundColor: '#ffffff'})
    const resize = new ResizeObserver(() => instance.resize())
    resize.observe(surface.current)
    return () => {
      resize.disconnect()
      instance.dispose()
      if (image) image.current = null
    }
  }, [option, image, onSelect])

  return <div className="chart" ref={surface} role="img" aria-label={label}/>
}

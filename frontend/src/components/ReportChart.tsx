import React, { useEffect, useRef } from 'react';
import * as echarts from 'echarts';
import type { AnalysisResult, Look } from '../types/report';
import { chartHeight, chartOption } from '../utils/reportChart';

interface ReportChartProps {
  result: AnalysisResult;
  look: Look;
  symbol: string;
}

export const ReportChart: React.FC<ReportChartProps> = ({ result, look, symbol }) => {
  const box = useRef<HTMLDivElement | null>(null);
  const chart = useRef<echarts.ECharts | null>(null);
  const height = chartHeight(result, look);

  useEffect(() => {
    const instance = echarts.init(box.current!, null, { renderer: 'svg' });
    chart.current = instance;
    const observer = new ResizeObserver(() => instance.resize());
    observer.observe(box.current!);
    return () => {
      observer.disconnect();
      instance.dispose();
    };
  }, []);

  useEffect(() => {
    chart.current?.setOption(chartOption(result, look, symbol), true);
    // Typing in the title or comment shouldn't redraw the chart.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [result, look.chart_type, look.colour, look.sort, symbol]);

  return <div ref={box} role="img" aria-label={`${look.title}. ${result.summary}`} style={{ height }} className="w-full" />;
};

import { Surface } from "@lobehub/ui/dashboard";
import { useState } from "react";
import { clock, fmt, type Snapshot } from "./domain";

export function Trend({ state }: { state: Snapshot }) {
  const [cursor, setCursor] = useState<number | null>(null);
  const points = Array.from(
    { length: 24 },
    (_, bucket) =>
      state.activity.find((p) => p.bucket === bucket) ?? {
        bucket,
        inbound: 0,
        outbound: 0,
      },
  );
  const units = Math.max(
    1,
    Math.ceil(Math.max(...points.flatMap((p) => [p.inbound, p.outbound])) / 4),
  );
  const x = (i: number) => (i * 690) / 23;
  const y = (n: number) => 164 - (n * 41) / units;
  const when = (i: number) =>
    clock(state.server_time - (23 - i) * 3600).slice(0, 5);
  const series = (key: "inbound" | "outbound") =>
    points.map((p, i) => [x(i), y(p[key])].join(",")).join(" ");
  const point = cursor === null ? null : points[cursor];
  const indicator = point ? point.bucket : 23;
  const selected = points[indicator];
  return (
    <Surface
      title="消息趋势"
      className="trend-card"
      extra={
        <div className="legend">
          <span>群消息</span>
          <span>回复含预览</span>
        </div>
      }
    >
      <div className="chart-space">
        <div className="y-axis">
          {[4, 3, 2, 1, 0].map((t) => (
            <small key={t}>{fmt(t * units)}</small>
          ))}
        </div>
        <div
          className="chart"
          tabIndex={0}
          role="slider"
          aria-label="过去 24 小时消息趋势"
          aria-valuemin={0}
          aria-valuemax={23}
          aria-valuenow={indicator}
          aria-valuetext={
            when(indicator) +
            " 前一小时，消息 " +
            selected.inbound +
            "，回复 " +
            selected.outbound
          }
          onPointerMove={(event) => {
            const box = event.currentTarget.getBoundingClientRect();
            setCursor(
              Math.max(
                0,
                Math.min(
                  23,
                  Math.round(((event.clientX - box.left) * 23) / box.width),
                ),
              ),
            );
          }}
          onPointerLeave={() => setCursor(null)}
          onFocus={() => setCursor((i) => i ?? 23)}
          onBlur={() => setCursor(null)}
          onKeyDown={(event) => {
            if (event.key === "ArrowLeft")
              setCursor(Math.max(0, indicator - 1));
            if (event.key === "ArrowRight")
              setCursor(Math.min(23, indicator + 1));
            if (event.key === "Escape") event.currentTarget.blur();
          }}
        >
          <svg
            viewBox="0 0 690 164"
            preserveAspectRatio="none"
            aria-hidden="true"
          >
            <defs>
              <linearGradient id="inbound-fade" x1="0" y1="0" x2="0" y2="1">
                <stop
                  offset="0%"
                  stopColor="var(--inbound)"
                  stopOpacity=".19"
                />
                <stop
                  offset="100%"
                  stopColor="var(--inbound)"
                  stopOpacity=".008"
                />
              </linearGradient>
            </defs>
            {[0, 1, 2, 3, 4].map((i) => (
              <line
                key={i}
                x1={0}
                y1={41 * i}
                x2={690}
                y2={41 * i}
                stroke="var(--lobe-color-border-secondary)"
                strokeDasharray={i === 4 ? "none" : "4 5"}
              />
            ))}
            <polygon
              points={"0,164 " + series("inbound") + " 690,164"}
              fill="url(#inbound-fade)"
            />
            {(["inbound", "outbound"] as const).map((key) => (
              <polyline
                key={key}
                points={series(key)}
                stroke={"var(--" + key + ")"}
                strokeWidth={2.3}
                fill="none"
                strokeLinejoin="round"
                strokeLinecap="round"
                vectorEffect="non-scaling-stroke"
              />
            ))}
            {point && (
              <line
                x1={x(indicator)}
                x2={x(indicator)}
                y1={0}
                y2={164}
                stroke="var(--lobe-color-text-tertiary)"
                strokeDasharray="4 4"
              />
            )}
          </svg>
          {point && (
            <div
              className={"data-tip " + (indicator > 13 ? "left" : "")}
              style={{ left: (100 * indicator) / 23 + "%" }}
            >
              <small>
                {when(indicator - 1)} – {when(indicator)}
              </small>
              <div>
                群消息 <b>{fmt(point.inbound)}</b>
              </div>
              <div>
                回复 <b>{fmt(point.outbound)}</b>
              </div>
            </div>
          )}
          <div className="x-axis">
            {[-1, 5, 11, 17, 23].map((i) => (
              <small key={i}>{i === 23 ? "现在" : when(i)}</small>
            ))}
          </div>
        </div>
      </div>
    </Surface>
  );
}

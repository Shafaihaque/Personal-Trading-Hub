import { useState, useEffect } from "react";
import { Card, Text, Group, Badge, Stack, Divider } from "@mantine/core";
import { IconClock } from "@tabler/icons-react";
import { OPEN, PRE_OPEN, isTradingDay, nyDate, sessionEnds } from "../utils/marketCalendar";

type Status = "pre-market" | "open" | "after-hours" | "closed";

interface MarketState {
  status: Status;
  timeET: string;       // e.g. "02:34:10 PM"
  countdown: string;    // e.g. "Opens in 1h 23m"
}

function getNYParts(now: Date) {
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone: "America/New_York",
    hour:    "2-digit",
    minute:  "2-digit",
    second:  "2-digit",
    hour12:  false,
  }).formatToParts(now);

  const get = (type: string) => parts.find((p) => p.type === type)?.value ?? "0";
  const h = parseInt(get("hour")) % 24;
  const m = parseInt(get("minute"));
  const s = parseInt(get("second"));

  return { h, m, s, totalMin: h * 60 + m };
}

function fmtCountdown(minutes: number): string {
  if (minutes <= 0) return "";
  const h = Math.floor(minutes / 60);
  const m = minutes % 60;
  if (h > 0) return `${h}h ${m}m`;
  return `${m}m`;
}

function computeState(now: Date): MarketState {
  const { h, m, s, totalMin } = getNYParts(now);
  const date = nyDate(now.getTime());
  const { close, afterHoursEnd } = sessionEnds(date);

  // Display time in 12-h format
  const period = h < 12 ? "AM" : "PM";
  const h12 = h % 12 === 0 ? 12 : h % 12;
  const timeET = `${String(h12).padStart(2, "0")}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")} ${period} ET`;

  if (!isTradingDay(date)) {
    const day = new Date(`${date}T00:00:00Z`).getUTCDay();
    const reason = day === 0 || day === 6 ? "weekend" : "holiday";
    return { status: "closed", timeET, countdown: `Market closed (${reason})` };
  }

  if (totalMin < PRE_OPEN) {
    const mins = PRE_OPEN - totalMin;
    return { status: "closed", timeET, countdown: `Pre-market in ${fmtCountdown(mins)}` };
  }
  if (totalMin < OPEN) {
    const mins = OPEN - totalMin;
    return { status: "pre-market", timeET, countdown: `Opens in ${fmtCountdown(mins)}` };
  }
  if (totalMin < close) {
    const mins = close - totalMin;
    return { status: "open", timeET, countdown: `Closes in ${fmtCountdown(mins)}` };
  }
  if (totalMin < afterHoursEnd) {
    const mins = afterHoursEnd - totalMin;
    return { status: "after-hours", timeET, countdown: `After-hours ends in ${fmtCountdown(mins)}` };
  }

  const tomorrow = new Date(`${date}T12:00:00Z`);
  tomorrow.setUTCDate(tomorrow.getUTCDate() + 1);
  const countdown = isTradingDay(tomorrow.toISOString().slice(0, 10))
    ? "Pre-market opens at 4:00 AM ET"
    : "Closed until the next trading day";
  return { status: "closed", timeET, countdown };
}

const STATUS_META: Record<Status, { label: string; color: string }> = {
  "open":         { label: "MARKET OPEN",   color: "green"  },
  "pre-market":   { label: "PRE-MARKET",    color: "yellow" },
  "after-hours":  { label: "AFTER-HOURS",   color: "orange" },
  "closed":       { label: "MARKET CLOSED", color: "gray"   },
};

export function MarketClock() {
  const [state, setState] = useState<MarketState>(() => computeState(new Date()));

  useEffect(() => {
    const id = setInterval(() => setState(computeState(new Date())), 1000);
    return () => clearInterval(id);
  }, []);

  const meta = STATUS_META[state.status];

  return (
    <Card radius="md" withBorder>
      <Group justify="space-between" mb="xs">
        <Text fw={600} fz="sm">Market</Text>
        <IconClock size={14} color="var(--mantine-color-dimmed)" />
      </Group>

      <Stack gap={6}>
        <Badge color={meta.color} variant="light" size="sm" radius="sm">
          {meta.label}
        </Badge>

        <Text fz="xs" fw={600} style={{ fontVariantNumeric: "tabular-nums" }}>
          {state.timeET}
        </Text>

        <Divider />

        <Text c="dimmed" fz="xs">{state.countdown}</Text>
      </Stack>
    </Card>
  );
}

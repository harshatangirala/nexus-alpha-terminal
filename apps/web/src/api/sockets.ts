import { useTerminal } from "../store";
import type { AlertEvent, Quote } from "./types";

function wsUrl(path: string): string {
  return `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}${path}`;
}

/** One market WebSocket for the whole UI, with reference-counted subscriptions and backoff reconnect. */
class MarketSocket {
  private ws: WebSocket | null = null;
  private refs = new Map<string, number>();
  private retry = 0;
  private started = false;

  start(): void {
    if (this.started) return;
    this.started = true;
    this.open();
  }

  private open(): void {
    const store = useTerminal.getState();
    store.setWs("connecting");
    const ws = new WebSocket(wsUrl("/ws/market"));
    this.ws = ws;
    ws.onopen = () => {
      this.retry = 0;
      useTerminal.getState().setWs("open");
      const keys = [...this.refs.keys()];
      if (keys.length) this.send({ op: "subscribe", keys });
    };
    ws.onmessage = (ev) => {
      let msg: { type?: string; items?: Quote[]; mode?: string; provider?: string };
      try {
        msg = JSON.parse(String(ev.data));
      } catch {
        return;
      }
      if (msg.type === "quotes" && msg.items) useTerminal.getState().upsertQuotes(msg.items);
      else if (msg.type === "hello" && msg.mode) useTerminal.getState().setMode(msg.mode, msg.provider ?? "");
    };
    ws.onclose = () => {
      this.ws = null;
      useTerminal.getState().setWs("closed");
      const delay = Math.min(15000, 500 * 2 ** this.retry++);
      window.setTimeout(() => this.open(), delay);
    };
    ws.onerror = () => ws.close();
  }

  private send(msg: object): void {
    if (this.ws?.readyState === WebSocket.OPEN) this.ws.send(JSON.stringify(msg));
  }

  acquire(keys: string[]): void {
    const fresh: string[] = [];
    for (const k of keys) {
      const n = this.refs.get(k) ?? 0;
      this.refs.set(k, n + 1);
      if (n === 0) fresh.push(k);
    }
    if (fresh.length) this.send({ op: "subscribe", keys: fresh });
  }

  release(keys: string[]): void {
    const gone: string[] = [];
    for (const k of keys) {
      const n = (this.refs.get(k) ?? 0) - 1;
      if (n <= 0) {
        this.refs.delete(k);
        gone.push(k);
      } else this.refs.set(k, n);
    }
    if (gone.length) this.send({ op: "unsubscribe", keys: gone });
  }

  activeCount(): number {
    return this.refs.size;
  }
}

export const market = new MarketSocket();

/** Alert events stream: in-app toast, store bump, optional desktop notification. */
export function startAlertSocket(): void {
  let retry = 0;
  const open = () => {
    const ws = new WebSocket(wsUrl("/ws/alerts"));
    ws.onopen = () => (retry = 0);
    ws.onmessage = (ev) => {
      let msg: { type?: string; event?: AlertEvent };
      try {
        msg = JSON.parse(String(ev.data));
      } catch {
        return;
      }
      if (msg.type !== "alert_event" || !msg.event) return;
      const e = msg.event;
      const st = useTerminal.getState();
      st.toast({ kind: "alert", title: `${e.simulated ? "[SIMULATED] " : ""}Alert: ${e.symbol}`, body: e.message, simulated: e.simulated });
      st.bumpAlerts();
      if ("Notification" in window && Notification.permission === "granted") {
        new Notification(`${e.simulated ? "[SIMULATED] " : ""}NEXUS alert - ${e.symbol}`, { body: e.message, tag: e.dedupe_key });
      }
    };
    ws.onclose = () => window.setTimeout(open, Math.min(15000, 1000 * 2 ** retry++));
    ws.onerror = () => ws.close();
  };
  open();
}

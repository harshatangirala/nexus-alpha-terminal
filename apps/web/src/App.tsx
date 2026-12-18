import { useEffect } from "react";
import { market, startAlertSocket } from "./api/sockets";
import { NavBar, PageView } from "./pages/Pages";
import { CommandPalette, StatusBar, Toasts, TopBar } from "./shell/Shell";
import { TickerTape } from "./shell/Ticker";
import { useTerminal, type PageId } from "./store";

export function App() {
  useEffect(() => {
    market.start();
    startAlertSocket();
    const onHash = () => {
      const [p, tab] = location.hash.replace(/^#\/?/, "").split("/");
      if (p && p !== useTerminal.getState().page) useTerminal.getState().setPage(p as PageId, tab);
    };
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);
  return (
    <div className="app">
      <TopBar />
      <TickerTape />
      <NavBar />
      <PageView />
      <StatusBar />
      <CommandPalette />
      <Toasts />
    </div>
  );
}

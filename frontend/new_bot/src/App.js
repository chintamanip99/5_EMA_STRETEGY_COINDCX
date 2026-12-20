// import { useEffect, useState } from "react";
// import "./App.css";

// // ---------------------------------------------------------------
// // Config: the three bots. Each one serves GET /fetch_balance.
// // Uses the hostname you opened the dashboard on, so it also works
// // when the bots run on another machine on your network.
// // ---------------------------------------------------------------
// const HOST = "15.135.235.111";
// const PORTS = [5001, 5002, 5003];
// const POLL_MS = 1000;
// const TIMEOUT_MS = 2500;

// // ---------------------------------------------------------------
// // Formatting helpers
// // ---------------------------------------------------------------
// const isNum = (n) => typeof n === "number" && Number.isFinite(n);

// const fmtPrice = (n) => {
//   if (!isNum(n)) return "–";
//   const d = n < 1 ? 5 : n < 100 ? 4 : 2;
//   return n.toFixed(d);
// };

// const fmtMoney = (n, signed = false) => {
//   if (!isNum(n)) return "–";
//   const abs = Math.abs(n).toLocaleString(undefined, {
//     minimumFractionDigits: 2,
//     maximumFractionDigits: 2,
//   });
//   if (!signed) return `${n < 0 ? "-" : ""}$${abs}`;
//   if (n === 0) return `$${abs}`;
//   return `${n > 0 ? "+" : "-"}$${abs}`;
// };

// const fmtPct = (n) => {
//   if (!isNum(n)) return "–";
//   return `${n > 0 ? "+" : ""}${n.toFixed(2)}%`;
// };

// const tone = (n) => (!isNum(n) || n === 0 ? "flat" : n > 0 ? "gain" : "loss");

// const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));

// // ---------------------------------------------------------------
// // App (single component)
// // ---------------------------------------------------------------
// export default function App() {
//   // { [port]: { data, error, updatedAt } }
//   const [bots, setBots] = useState({});

//   useEffect(() => {
//     let stopped = false;

//     const pull = async (port) => {
//       const ctrl = new AbortController();
//       const timer = setTimeout(() => ctrl.abort(), TIMEOUT_MS);
//       try {
//         const res = await fetch(`http://${HOST}:${port}/fetch_balance`, {
//           signal: ctrl.signal,
//         });
//         if (!res.ok) throw new Error(`HTTP ${res.status}`);
//         const data = await res.json();
//         return { port, data, error: null, updatedAt: Date.now() };
//       } catch (e) {
//         return {
//           port,
//           data: null,
//           error: e.name === "AbortError" ? "Timed out" : e.message || "Unreachable",
//         };
//       } finally {
//         clearTimeout(timer);
//       }
//     };

//     const tick = async () => {
//       const results = await Promise.all(PORTS.map(pull));
//       if (stopped) return;
//       setBots((prev) => {
//         const next = { ...prev };
//         results.forEach((r) => {
//           const old = prev[r.port] || {};
//           next[r.port] = r.data
//             ? { data: r.data, error: null, updatedAt: r.updatedAt }
//             : // keep the last good data on screen, but flag it as offline
//               { data: old.data || null, error: r.error, updatedAt: old.updatedAt };
//         });
//         return next;
//       });
//     };

//     tick();
//     const id = setInterval(tick, POLL_MS);
//     return () => {
//       stopped = true;
//       clearInterval(id);
//     };
//   }, []);

//   // ---- totals across every bot that has reported at least once ----
//   const reporting = PORTS.map((p) => bots[p]?.data).filter(Boolean);
//   const sum = (key) => reporting.reduce((a, d) => a + (isNum(d[key]) ? d[key] : 0), 0);
//   const totalCapital = sum("initial_capital");
//   const totalEquity = sum("current_balance");
//   const totalPnl = sum("total_pnl");
//   const livePnl = sum("current_pnl");
//   const openCount = reporting.filter((d) => d.position).length;
//   const onlineCount = PORTS.filter((p) => bots[p]?.data && !bots[p]?.error).length;
//   const totalPct = totalCapital ? (totalPnl / totalCapital) * 100 : null;

//   return (
//     <div className="desk">
//       <header className="desk-head">
//         <div>
//           <h1>Bot monitor</h1>
//           <p className="muted">
//             {onlineCount} of {PORTS.length} bots online · updates every second
//           </p>
//         </div>

//         <dl className="totals">
//           <div>
//             <dt>Combined balance</dt>
//             <dd>{reporting.length ? fmtMoney(totalEquity) : "–"}</dd>
//           </div>
//           <div>
//             <dt>Total P&amp;L</dt>
//             <dd className={tone(totalPnl)}>
//               {reporting.length ? fmtMoney(totalPnl, true) : "–"}
//               <small>{fmtPct(totalPct)}</small>
//             </dd>
//           </div>
//           <div>
//             <dt>Live P&amp;L</dt>
//             <dd className={tone(livePnl)}>
//               {reporting.length ? fmtMoney(livePnl, true) : "–"}
//             </dd>
//           </div>
//           <div>
//             <dt>Open positions</dt>
//             <dd>{openCount}</dd>
//           </div>
//         </dl>
//       </header>

//       <main className="bots">
//         {PORTS.map((port) => {
//           const slot = bots[port];
//           const d = slot?.data;
//           const offline = !slot || !!slot.error;
//           const pos = d?.position;
//           const alert = d?.alert;

//           // ---- price ladder geometry (only when a position is open) ----
//           let ladder = null;
//           if (pos && isNum(pos.sl_price) && isNum(pos.target_price)) {
//             const lo = Math.min(pos.sl_price, pos.target_price);
//             const hi = Math.max(pos.sl_price, pos.target_price);
//             const span = hi - lo || 1;
//             const at = (v) => clamp(((v - lo) / span) * 100, 0, 100);
//             const isLong = pos.type === "long";
//             ladder = {
//               entry: at(pos.entry_price),
//               last: isNum(pos.last_price) ? clamp(at(pos.last_price), 1.5, 98.5) : null,
//               left: isLong
//                 ? { name: "Stop loss", kind: "loss", price: pos.sl_price }
//                 : { name: "Target", kind: "gain", price: pos.target_price },
//               right: isLong
//                 ? { name: "Target", kind: "gain", price: pos.target_price }
//                 : { name: "Stop loss", kind: "loss", price: pos.sl_price },
//             };
//           }

//           return (
//             <section
//               key={port}
//               className={`bot ${offline ? "is-offline" : ""}`}
//               aria-label={`Bot on port ${port}`}
//             >
//               {/* ---------- header ---------- */}
//               <div className="bot-head">
//                 <div className="bot-title">
//                   <span className={`dot ${offline ? "off" : d?.ws_connected ? "on" : "warn"}`} />
//                   <h2>{d?.pair || `Bot :${port}`}</h2>
//                   {d?.timeframe && <span className="chip">{d.timeframe}</span>}
//                   {d && (
//                     <span className="chip">{d.paper_trading ? "Paper" : "Live money"}</span>
//                   )}
//                 </div>
//                 <div className="bot-price">
//                   <span className="muted">Last price</span>
//                   <strong>{fmtPrice(d?.last_price)}</strong>
//                 </div>
//               </div>

//               {offline && (
//                 <p className="banner">
//                   {d
//                     ? `Connection lost (${slot.error}). Showing the last data received.`
//                     : `Can't reach port ${port}${slot?.error ? ` (${slot.error})` : ""}. Start the bot and check its port.`}
//                 </p>
//               )}
//               {!offline && d && !d.ws_connected && (
//                 <p className="banner warn">Bot is running but its price feed is disconnected.</p>
//               )}

//               {d && (
//                 <>
//                   {/* ---------- balances & P&L ---------- */}
//                   <div className="figures">
//                     <div className="fig">
//                       <span className="label">Current balance</span>
//                       <span className="value">{fmtMoney(d.current_balance)}</span>
//                     </div>
//                     <div className="fig">
//                       <span className="label">Balance till now</span>
//                       <span className="value">{fmtMoney(d.balance_till_now)}</span>
//                     </div>
//                     <div className="fig">
//                       <span className="label">Current P&amp;L</span>
//                       <span className={`value ${tone(d.current_pnl)}`}>
//                         {fmtMoney(d.current_pnl, true)}
//                       </span>
//                     </div>
//                     <div className="fig">
//                       <span className="label">P&amp;L till now</span>
//                       <span className={`value ${tone(d.pnl_till_now)}`}>
//                         {fmtMoney(d.pnl_till_now, true)}
//                       </span>
//                     </div>
//                   </div>

//                   <div className="total-row">
//                     <span className="label">Total P&amp;L</span>
//                     <span className={`value ${tone(d.total_pnl)}`}>
//                       {fmtMoney(d.total_pnl, true)} <small>{fmtPct(d.total_pnl_pct)}</small>
//                     </span>
//                     <span className="muted">of {fmtMoney(d.initial_capital)} starting capital</span>
//                   </div>

//                   {/* ---------- position ---------- */}
//                   <div className="position">
//                     {pos ? (
//                       <>
//                         <div className="position-head">
//                           <span className={`side ${pos.type}`}>
//                             {pos.type === "long" ? "Long" : "Short"}
//                           </span>
//                           <span className={`live ${tone(pos.live_pnl)}`}>
//                             {fmtMoney(pos.live_pnl, true)}
//                             <small>{fmtPct(pos.live_pnl_pct)}</small>
//                           </span>
//                         </div>

//                         {ladder && (
//                           <div className="ladder" aria-label="Price between stop loss and target">
//                             <div className="track">
//                               <span
//                                 className={`zone ${ladder.left.kind}`}
//                                 style={{ left: 0, width: `${ladder.entry}%` }}
//                               />
//                               <span
//                                 className={`zone ${ladder.right.kind}`}
//                                 style={{ left: `${ladder.entry}%`, right: 0 }}
//                               />
//                               <span className="entry-tick" style={{ left: `${ladder.entry}%` }} />
//                               {ladder.last !== null && (
//                                 <span
//                                   className={`last-pin ${tone(pos.live_pnl)}`}
//                                   style={{ left: `${ladder.last}%` }}
//                                 />
//                               )}
//                             </div>
//                             <div className="ladder-labels">
//                               <span className="end start">
//                                 <em>{ladder.left.name}</em>
//                                 {fmtPrice(ladder.left.price)}
//                               </span>
//                               <span className="mid" style={{ left: `${ladder.entry}%` }}>
//                                 <em>Entry</em>
//                                 {fmtPrice(pos.entry_price)}
//                               </span>
//                               <span className="end finish">
//                                 <em>{ladder.right.name}</em>
//                                 {fmtPrice(ladder.right.price)}
//                               </span>
//                             </div>
//                           </div>
//                         )}

//                         <dl className="details">
//                           <div>
//                             <dt>Quantity</dt>
//                             <dd>{pos.qty}</dd>
//                           </div>
//                           <div>
//                             <dt>Capital used</dt>
//                             <dd>{fmtMoney(pos.capital_used)}</dd>
//                           </div>
//                           <div>
//                             <dt>Max loss</dt>
//                             <dd className="loss">{fmtMoney(-Math.abs(pos.max_loss), true)}</dd>
//                           </div>
//                           <div>
//                             <dt>Max profit</dt>
//                             <dd className="gain">{fmtMoney(Math.abs(pos.max_profit), true)}</dd>
//                           </div>
//                           <div className="wide">
//                             <dt>Opened</dt>
//                             <dd>{pos.entry_time}</dd>
//                           </div>
//                         </dl>
//                       </>
//                     ) : (
//                       <div className="no-position">
//                         <strong>No open position</strong>
//                         {alert ? (
//                           <p>
//                             Waiting for a {alert.type} breakout: price must go{" "}
//                             {alert.type === "bullish" ? "above" : "below"}{" "}
//                             <b>{fmtPrice(alert.entry_trigger)}</b> before this candle closes.
//                           </p>
//                         ) : (
//                           <p>No alert candle yet. The bot is watching for the next setup.</p>
//                         )}
//                       </div>
//                     )}
//                   </div>

//                   {/* ---------- stats ---------- */}
//                   <dl className="stats">
//                     <div>
//                       <dt>Trades</dt>
//                       <dd>{d.stats?.total_trades ?? 0}</dd>
//                     </div>
//                     <div>
//                       <dt>Wins</dt>
//                       <dd className="gain">{d.stats?.wins ?? 0}</dd>
//                     </div>
//                     <div>
//                       <dt>Losses</dt>
//                       <dd className="loss">{d.stats?.losses ?? 0}</dd>
//                     </div>
//                     <div>
//                       <dt>Win rate</dt>
//                       <dd>{isNum(d.stats?.win_rate) ? `${d.stats.win_rate.toFixed(0)}%` : "–"}</dd>
//                     </div>
//                   </dl>

//                   <p className="foot muted">
//                     Port {port} · started {d.started_at} · server time {d.server_time}
//                   </p>
//                 </>
//               )}
//             </section>
//           );
//         })}
//       </main>
//     </div>
//   );
// }
import { useEffect, useState } from "react";
import "./App.css";

// ---------------------------------------------------------------
// Config: one full link per bot. Each one serves GET /fetch_balance.
// Change any link here without affecting the others.
// ---------------------------------------------------------------
const BOT_URLS = {
  5001: "https://perch-obstinate-fanning.ngrok-free.dev/fetch_balance",
  5002: "https://alaska-patrick-stadium-minus.trycloudflare.com/fetch_balance",
  5003: "https://impact-tube-becomes-education.trycloudflare.com/fetch_balance",
};
const PORTS = [5001, 5002, 5003];
const POLL_MS = 10000;
const TIMEOUT_MS = 8000;

// ---------------------------------------------------------------
// Formatting helpers
// ---------------------------------------------------------------
const isNum = (n) => typeof n === "number" && Number.isFinite(n);

const fmtPrice = (n) => {
  if (!isNum(n)) return "–";
  const d = n < 1 ? 5 : n < 100 ? 4 : 2;
  return n.toFixed(d);
};

// Pair ending in INR -> ₹, anything else (USDT) -> $
const currencyOf = (pair) =>
  /INR([._-]?(P|PERP))?$/i.test(String(pair || "").trim()) ? "₹" : "$";

const fmtMoney = (n, cur, signed = false) => {
  if (!isNum(n)) return "–";
  // ₹ uses Indian digit grouping (1,00,000.00), $ uses 100,000.00
  const abs = Math.abs(n).toLocaleString(cur === "₹" ? "en-IN" : "en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
  const sign = n < 0 ? "-" : signed && n > 0 ? "+" : "";
  return `${sign}${cur}${abs}`;
};

const fmtPct = (n) => {
  if (!isNum(n)) return "–";
  return `${n > 0 ? "+" : ""}${n.toFixed(2)}%`;
};

const tone = (n) => (!isNum(n) || n === 0 ? "flat" : n > 0 ? "gain" : "loss");

const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));

// ---------------------------------------------------------------
// App (single component)
// ---------------------------------------------------------------
export default function App() {
  // { [port]: { data, error, updatedAt } }
  const [bots, setBots] = useState({});

  useEffect(() => {
    let stopped = false;

    const pull = async (port) => {
      const ctrl = new AbortController();
      const timer = setTimeout(() => ctrl.abort(), TIMEOUT_MS);
      try {
        const res = await fetch(BOT_URLS[port], {
          signal: ctrl.signal,
          headers: { "ngrok-skip-browser-warning": "true" },
        });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const data = await res.json();
        return { port, data, error: null, updatedAt: Date.now() };
      } catch (e) {
        return {
          port,
          data: null,
          error: e.name === "AbortError" ? "Timed out" : e.message || "Unreachable",
        };
      } finally {
        clearTimeout(timer);
      }
    };

    const tick = async () => {
      const results = await Promise.all(PORTS.map(pull));
      if (stopped) return;
      setBots((prev) => {
        const next = { ...prev };
        results.forEach((r) => {
          const old = prev[r.port] || {};
          next[r.port] = r.data
            ? { data: r.data, error: null, updatedAt: r.updatedAt }
            : // keep the last good data on screen, but flag it as offline
              { data: old.data || null, error: r.error, updatedAt: old.updatedAt };
        });
        return next;
      });
    };

    tick();
    const id = setInterval(tick, POLL_MS);
    return () => {
      stopped = true;
      clearInterval(id);
    };
  }, []);

  // ---- totals across every bot that has reported at least once ----
  const reporting = PORTS.map((p) => bots[p]?.data).filter(Boolean);
  const openCount = reporting.filter((d) => d.position).length;
  const onlineCount = PORTS.filter((p) => bots[p]?.data && !bots[p]?.error).length;

  // ₹ and $ are never added together: one set of totals per currency
  const totals = ["$", "₹"]
    .map((cur) => {
      const list = reporting.filter((d) => currencyOf(d.pair) === cur);
      const sum = (key) => list.reduce((a, d) => a + (isNum(d[key]) ? d[key] : 0), 0);
      const capital = sum("initial_capital");
      const pnl = sum("total_pnl");
      return {
        cur,
        count: list.length,
        equity: sum("current_balance"),
        pnl,
        live: sum("current_pnl"),
        pct: capital ? (pnl / capital) * 100 : null,
      };
    })
    .filter((t) => t.count);

  return (
    <div className="desk">
      <header className="desk-head">
        <div>
          <h1>Bot monitor</h1>
          <p className="muted">
            {onlineCount} of {PORTS.length} bots online · updates every 10 seconds
          </p>
        </div>

        <dl className="totals">
          <div>
            <dt>Combined balance</dt>
            <dd>
              {totals.length
                ? totals.map((t) => (
                    <span key={t.cur} style={{ display: "block" }}>
                      {fmtMoney(t.equity, t.cur)}
                    </span>
                  ))
                : "–"}
            </dd>
          </div>
          <div>
            <dt>Total P&amp;L</dt>
            <dd>
              {totals.length
                ? totals.map((t) => (
                    <span key={t.cur} className={tone(t.pnl)} style={{ display: "block" }}>
                      {fmtMoney(t.pnl, t.cur, true)}
                      <small>{fmtPct(t.pct)}</small>
                    </span>
                  ))
                : "–"}
            </dd>
          </div>
          <div>
            <dt>Live P&amp;L</dt>
            <dd>
              {totals.length
                ? totals.map((t) => (
                    <span key={t.cur} className={tone(t.live)} style={{ display: "block" }}>
                      {fmtMoney(t.live, t.cur, true)}
                    </span>
                  ))
                : "–"}
            </dd>
          </div>
          <div>
            <dt>Open positions</dt>
            <dd>{openCount}</dd>
          </div>
        </dl>
      </header>

      <main className="bots">
        {PORTS.map((port) => {
          const slot = bots[port];
          const d = slot?.data;
          const offline = !slot || !!slot.error;
          const pos = d?.position;
          const alert = d?.alert;
          const cur = currencyOf(d?.pair);

          // ---- price ladder geometry (only when a position is open) ----
          let ladder = null;
          if (pos && isNum(pos.sl_price) && isNum(pos.target_price)) {
            const lo = Math.min(pos.sl_price, pos.target_price);
            const hi = Math.max(pos.sl_price, pos.target_price);
            const span = hi - lo || 1;
            const at = (v) => clamp(((v - lo) / span) * 100, 0, 100);
            const isLong = pos.type === "long";
            ladder = {
              entry: at(pos.entry_price),
              last: isNum(pos.last_price) ? clamp(at(pos.last_price), 1.5, 98.5) : null,
              left: isLong
                ? { name: "Stop loss", kind: "loss", price: pos.sl_price }
                : { name: "Target", kind: "gain", price: pos.target_price },
              right: isLong
                ? { name: "Target", kind: "gain", price: pos.target_price }
                : { name: "Stop loss", kind: "loss", price: pos.sl_price },
            };
          }

          return (
            <section
              key={port}
              className={`bot ${offline ? "is-offline" : ""}`}
              aria-label={`Bot on port ${port}`}
            >
              {/* ---------- header ---------- */}
              <div className="bot-head">
                <div className="bot-title">
                  <span className={`dot ${offline ? "off" : d?.ws_connected ? "on" : "warn"}`} />
                  <h2>{d?.pair || `Bot :${port}`}</h2>
                  {d?.timeframe && <span className="chip">{d.timeframe}</span>}
                  {d && (
                    <span className="chip">{d.paper_trading ? "Paper" : "Live money"}</span>
                  )}
                </div>
                <div className="bot-price">
                  <span className="muted">Last price</span>
                  <strong>{fmtPrice(d?.last_price)}</strong>
                </div>
              </div>

              {offline && (
                <p className="banner">
                  {d
                    ? `Connection lost (${slot.error}). Showing the last data received.`
                    : `Can't reach bot ${port}${slot?.error ? ` (${slot.error})` : ""}. Start the bot and check its link.`}
                </p>
              )}
              {!offline && d && !d.ws_connected && (
                <p className="banner warn">Bot is running but its price feed is disconnected.</p>
              )}

              {d && (
                <>
                  {/* ---------- balances & P&L ---------- */}
                  <div className="figures">
                    <div className="fig">
                      <span className="label">Current balance</span>
                      <span className="value">{fmtMoney(d.current_balance, cur)}</span>
                    </div>
                    <div className="fig">
                      <span className="label">Balance till now</span>
                      <span className="value">{fmtMoney(d.balance_till_now, cur)}</span>
                    </div>
                    <div className="fig">
                      <span className="label">Current P&amp;L</span>
                      <span className={`value ${tone(d.current_pnl)}`}>
                        {fmtMoney(d.current_pnl, cur, true)}
                      </span>
                    </div>
                    <div className="fig">
                      <span className="label">P&amp;L till now</span>
                      <span className={`value ${tone(d.pnl_till_now)}`}>
                        {fmtMoney(d.pnl_till_now, cur, true)}
                      </span>
                    </div>
                  </div>

                  <div className="total-row">
                    <span className="label">Total P&amp;L</span>
                    <span className={`value ${tone(d.total_pnl)}`}>
                      {fmtMoney(d.total_pnl, cur, true)} <small>{fmtPct(d.total_pnl_pct)}</small>
                    </span>
                    <span className="muted">of {fmtMoney(d.initial_capital, cur)} starting capital</span>
                  </div>

                  {/* ---------- position ---------- */}
                  <div className="position">
                    {pos ? (
                      <>
                        <div className="position-head">
                          <span className={`side ${pos.type}`}>
                            {pos.type === "long" ? "Long" : "Short"}
                          </span>
                          <span className={`live ${tone(pos.live_pnl)}`}>
                            {fmtMoney(pos.live_pnl, cur, true)}
                            <small>{fmtPct(pos.live_pnl_pct)}</small>
                          </span>
                        </div>

                        {ladder && (
                          <div className="ladder" aria-label="Price between stop loss and target">
                            <div className="track">
                              <span
                                className={`zone ${ladder.left.kind}`}
                                style={{ left: 0, width: `${ladder.entry}%` }}
                              />
                              <span
                                className={`zone ${ladder.right.kind}`}
                                style={{ left: `${ladder.entry}%`, right: 0 }}
                              />
                              <span className="entry-tick" style={{ left: `${ladder.entry}%` }} />
                              {ladder.last !== null && (
                                <span
                                  className={`last-pin ${tone(pos.live_pnl)}`}
                                  style={{ left: `${ladder.last}%` }}
                                />
                              )}
                            </div>
                            <div className="ladder-labels">
                              <span className="end start">
                                <em>{ladder.left.name}</em>
                                {fmtPrice(ladder.left.price)}
                              </span>
                              <span className="mid" style={{ left: `${ladder.entry}%` }}>
                                <em>Entry</em>
                                {fmtPrice(pos.entry_price)}
                              </span>
                              <span className="end finish">
                                <em>{ladder.right.name}</em>
                                {fmtPrice(ladder.right.price)}
                              </span>
                            </div>
                          </div>
                        )}

                        <dl className="details">
                          <div>
                            <dt>Quantity</dt>
                            <dd>{pos.qty}</dd>
                          </div>
                          <div>
                            <dt>Capital used</dt>
                            <dd>{fmtMoney(pos.capital_used, cur)}</dd>
                          </div>
                          <div>
                            <dt>Max loss</dt>
                            <dd className="loss">{fmtMoney(-Math.abs(pos.max_loss), cur, true)}</dd>
                          </div>
                          <div>
                            <dt>Max profit</dt>
                            <dd className="gain">{fmtMoney(Math.abs(pos.max_profit), cur, true)}</dd>
                          </div>
                          <div className="wide">
                            <dt>Opened</dt>
                            <dd>{pos.entry_time}</dd>
                          </div>
                        </dl>
                      </>
                    ) : (
                      <div className="no-position">
                        <strong>No open position</strong>
                        {alert ? (
                          <p>
                            Waiting for a {alert.type} breakout: price must go{" "}
                            {alert.type === "bullish" ? "above" : "below"}{" "}
                            <b>{fmtPrice(alert.entry_trigger)}</b> before this candle closes.
                          </p>
                        ) : (
                          <p>No alert candle yet. The bot is watching for the next setup.</p>
                        )}
                      </div>
                    )}
                  </div>

                  {/* ---------- stats ---------- */}
                  <dl className="stats">
                    <div>
                      <dt>Trades</dt>
                      <dd>{d.stats?.total_trades ?? 0}</dd>
                    </div>
                    <div>
                      <dt>Wins</dt>
                      <dd className="gain">{d.stats?.wins ?? 0}</dd>
                    </div>
                    <div>
                      <dt>Losses</dt>
                      <dd className="loss">{d.stats?.losses ?? 0}</dd>
                    </div>
                    <div>
                      <dt>Win rate</dt>
                      <dd>{isNum(d.stats?.win_rate) ? `${d.stats.win_rate.toFixed(0)}%` : "–"}</dd>
                    </div>
                  </dl>

                  <p className="foot muted">
                    Port {port} · started {d.started_at} · server time {d.server_time}
                  </p>
                </>
              )}
            </section>
          );
        })}
      </main>
    </div>
  );
}

/* nova-emu.js — Redroid emulator dashboard INSIDE Meta Creator.
 * Ported from the standalone redroid-dashboard (instances, apps, images,
 * SIM/device spoof, device lab, humanize). Everything is scoped under
 * #emu-root (CSS + ids + queries); inline handlers via window.EmuDash.
 * Backend: /api/emu/* (server/emu/dash.js). Polling pauses while hidden.
 */
(function () {
  'use strict';
  var emuRoot = null;
  function shell() {
    emuRoot = document.getElementById('emu-root');
    if (!emuRoot || emuRoot.dataset.emuInit) return;
    emuRoot.dataset.emuInit = '1';
    var st = document.createElement('style');
    st.textContent = `#emu-root{
  --bg:#0a0c12;--bg2:#0e111a;--panel:#131723;--panel2:#181d2b;--line:#222a3b;--line2:#2c364b;
  --tx:#e8ebf3;--mut:#8590a8;--dim:#566078;
  --ac:#7c8cff;--ac2:#4de1c1;--ok:#34d399;--bad:#f87171;--warn:#fbbf24;
  --grad:linear-gradient(135deg,#7c8cff,#4de1c1);
  --r:14px;--shadow:0 10px 30px -12px rgba(0,0,0,.6)
}#emu-root *{box-sizing:border-box}#emu-root body{margin:0;background:radial-gradient(1200px 600px at 80% -10%,rgba(124,140,255,.10),transparent 60%),radial-gradient(900px 500px at -10% 110%,rgba(77,225,193,.07),transparent 60%),var(--bg);
  color:var(--tx);font:14px/1.5 Inter,system-ui,sans-serif;-webkit-font-smoothing:antialiased}#emu-root .mono{font-family:'JetBrains Mono',ui-monospace,monospace}#emu-root svg{width:16px;height:16px;stroke:currentColor;fill:none;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round;flex:none}#emu-root .app{display:grid;grid-template-columns:232px 1fr;min-height:100%}#emu-root aside.nav{background:rgba(14,17,26,.7);backdrop-filter:blur(8px);border-right:1px solid var(--line);padding:20px 14px;position:sticky;top:0;height:100vh;display:flex;flex-direction:column;gap:4px}#emu-root .brand{display:flex;align-items:center;gap:10px;padding:4px 10px 18px;font-weight:700;font-size:16px;letter-spacing:-.01em}#emu-root .logo{width:32px;height:32px;border-radius:9px;background:var(--grad);display:grid;place-items:center;color:#071018}#emu-root .logo svg{width:18px;height:18px;stroke-width:2.2}#emu-root .nav button{all:unset;cursor:pointer;display:flex;align-items:center;gap:10px;padding:9px 12px;border-radius:10px;color:var(--mut);font-weight:500;transition:.15s}#emu-root .nav button:hover{background:var(--panel);color:var(--tx)}#emu-root .nav button.on{background:linear-gradient(90deg,rgba(124,140,255,.18),rgba(124,140,255,.04));color:var(--tx);box-shadow:inset 2px 0 0 var(--ac)}#emu-root .nav .count{margin-left:auto;font-size:11px;background:var(--panel2);border:1px solid var(--line);padding:0 7px;border-radius:99px;color:var(--mut)}#emu-root .nav .sp{flex:1}#emu-root .hostbox{border:1px solid var(--line);background:var(--panel);border-radius:12px;padding:12px;font-size:12px;color:var(--mut)}#emu-root .bar{height:6px;border-radius:9px;background:var(--panel2);overflow:hidden;margin:6px 0 10px}#emu-root .bar i{display:block;height:100%;background:var(--grad);border-radius:9px;transition:width .6s}#emu-root .chips{display:flex;flex-wrap:wrap;gap:5px}#emu-root .chip{font-size:11px;padding:1px 8px;border-radius:99px;border:1px solid var(--line);color:var(--mut);display:inline-flex;align-items:center;gap:5px}#emu-root .chip::before{content:"";width:6px;height:6px;border-radius:50%;background:var(--bad)}#emu-root .chip.ok::before{background:var(--ok)}#emu-root .chip.ok{color:var(--tx)}#emu-root main{padding:28px 32px 60px;max-width:1280px;width:100%}#emu-root .top{display:flex;align-items:flex-end;justify-content:space-between;gap:16px;margin-bottom:22px;flex-wrap:wrap}#emu-root h1{margin:0;font-size:24px;letter-spacing:-.02em}#emu-root .sub{color:var(--mut);margin-top:2px}#emu-root .view{display:none;animation:emu-in .25s ease}#emu-root .view.on{display:block}@keyframes emu-in{from{opacity:0;transform:translateY(6px)}to{opacity:1;transform:none}}#emu-root button.b,#emu-root .b{font:inherit;font-weight:500;font-size:13px;color:var(--tx);background:var(--panel2);border:1px solid var(--line2);border-radius:9px;padding:7px 12px;cursor:pointer;display:inline-flex;align-items:center;gap:7px;transition:.15s}#emu-root .b:hover{border-color:var(--ac);background:#1d2335}#emu-root .b.pri{background:var(--grad);border:0;color:#06121a;font-weight:600}#emu-root .b.pri:hover{filter:brightness(1.08)}#emu-root .b.dng:hover{border-color:var(--bad);color:var(--bad);background:rgba(248,113,113,.08)}#emu-root .b.sm{padding:5px 9px;font-size:12px}#emu-root .b.ic{padding:6px 8px}#emu-root .b:disabled{opacity:.5;cursor:default}#emu-root input,#emu-root select{font:inherit;color:var(--tx);background:var(--bg2);border:1px solid var(--line2);border-radius:9px;padding:8px 11px;width:100%;transition:.15s;outline:none}#emu-root input:focus,#emu-root select:focus{border-color:var(--ac);box-shadow:0 0 0 3px rgba(124,140,255,.15)}#emu-root label{display:block;font-size:12px;font-weight:500;color:var(--mut)}#emu-root label>input,#emu-root label>select{margin-top:5px}#emu-root label.chk{display:flex;align-items:center;gap:8px;color:var(--tx);cursor:pointer}#emu-root label.chk input{width:auto;margin:0}#emu-root .grid2{display:grid;grid-template-columns:1fr 1fr;gap:12px}#emu-root .grid3{display:grid;grid-template-columns:repeat(3,1fr);gap:12px}#emu-root .card{background:linear-gradient(180deg,var(--panel),var(--bg2));border:1px solid var(--line);border-radius:var(--r);padding:18px;box-shadow:var(--shadow)}#emu-root .card h3{margin:0 0 14px;font-size:15px;display:flex;align-items:center;gap:8px}#emu-root .muted{color:var(--mut);font-size:12.5px}#emu-root .cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(480px,1fr));gap:18px}@media(max-width:560px){#emu-root .cards{grid-template-columns:1fr}}#emu-root .inst{display:grid;grid-template-columns:170px 1fr;gap:18px;position:relative;overflow:hidden}#emu-root .inst.run::after{content:"";position:absolute;inset:0 0 auto 0;height:2px;background:var(--grad)}#emu-root .phone{width:170px;border-radius:26px;padding:6px;background:#05070b;border:1px solid var(--line2);box-shadow:0 10px 24px -10px #000;align-self:start}#emu-root .phone .scr{aspect-ratio:9/16;border-radius:20px;background:#000 center/cover;display:grid;place-items:center;color:var(--dim);font-size:11px;overflow:hidden;text-align:center}#emu-root .phone img{width:100%;height:100%;object-fit:cover;display:block}#emu-root .ih{display:flex;align-items:center;gap:8px;flex-wrap:wrap}#emu-root .ih b{font-size:16px;letter-spacing:-.01em}#emu-root .badge{font-size:11px;font-weight:600;padding:2px 9px;border-radius:99px;border:1px solid var(--line2);color:var(--mut)}#emu-root .badge.on{color:var(--ok);border-color:rgba(52,211,153,.4);background:rgba(52,211,153,.08)}#emu-root .badge.g{color:var(--ac2);border-color:rgba(77,225,193,.4);background:rgba(77,225,193,.08)}#emu-root .badge.w{color:var(--warn);border-color:rgba(251,191,36,.4);background:rgba(251,191,36,.08)}#emu-root .kv{display:grid;grid-template-columns:auto 1fr;gap:3px 12px;margin:12px 0;font-size:12.5px}#emu-root .kv span:nth-child(odd){color:var(--dim)}#emu-root .kv .mono{font-size:12px;word-break:break-all}#emu-root .row{display:flex;gap:6px;flex-wrap:wrap;margin-top:8px}#emu-root pre{background:#06080d;border:1px solid var(--line);border-radius:10px;padding:10px;max-height:220px;overflow:auto;font:11.5px/1.5 'JetBrains Mono',monospace;white-space:pre-wrap;margin:10px 0 0;color:#aeb8d0}#emu-root .empty{text-align:center;padding:60px 20px;border:1px dashed var(--line2);border-radius:var(--r);color:var(--mut)}#emu-root .empty svg{width:34px;height:34px;color:var(--dim);margin-bottom:8px}#emu-root .drop{border:2px dashed var(--line2);border-radius:var(--r);padding:36px;text-align:center;color:var(--mut);transition:.2s;cursor:pointer;background:rgba(124,140,255,.02)}#emu-root .drop:hover,#emu-root .drop.over{border-color:var(--ac);color:var(--tx);background:rgba(124,140,255,.07)}#emu-root .drop svg{width:30px;height:30px;color:var(--ac);margin-bottom:6px}#emu-root .apps .app{display:flex;justify-content:space-between;align-items:center;gap:8px;padding:10px 4px;border-bottom:1px solid var(--line)}#emu-root .apps .app:last-child{border:0}#emu-root .queue div{display:flex;justify-content:space-between;padding:6px 0;font-size:12.5px;border-bottom:1px solid var(--line)}#emu-root .imgrow{display:flex;justify-content:space-between;align-items:center;padding:11px 0;border-bottom:1px solid var(--line)}#emu-root .imgrow:last-child{border:0}#emu-root .split{display:grid;grid-template-columns:1.1fr 1fr;gap:18px}@media(max-width:980px){#emu-root .split{grid-template-columns:1fr}}#emu-root .stats{display:grid;grid-template-columns:repeat(4,1fr);gap:14px;margin-bottom:22px}@media(max-width:900px){#emu-root .stats{grid-template-columns:repeat(2,1fr)}}#emu-root .tile{position:relative;overflow:hidden;background:linear-gradient(160deg,var(--panel2),var(--bg2));border:1px solid var(--line);border-radius:var(--r);padding:16px 18px}#emu-root .tile::before{content:"";position:absolute;right:-30px;top:-30px;width:110px;height:110px;border-radius:50%;background:var(--glow,rgba(124,140,255,.16));filter:blur(18px)}#emu-root .tile .l{font-size:12px;color:var(--mut);font-weight:500;display:flex;align-items:center;gap:7px;position:relative}#emu-root .tile .v{font-size:28px;font-weight:700;letter-spacing:-.03em;margin-top:4px;position:relative}#emu-root .tile .v small{font-size:13px;color:var(--mut);font-weight:500;letter-spacing:0;margin-left:4px}#emu-root .tile.g{--glow:rgba(77,225,193,.18)}#emu-root .tile.o{--glow:rgba(52,211,153,.18)}#emu-root .tile.w{--glow:rgba(251,191,36,.16)}#emu-root .search{width:240px;flex:none}#emu-root .inst{transition:transform .2s,border-color .2s,box-shadow .2s}#emu-root .inst:hover{transform:translateY(-3px);border-color:var(--line2);box-shadow:0 18px 40px -16px rgba(0,0,0,.8),0 0 0 1px rgba(124,140,255,.12)}#emu-root .inst.run .phone{box-shadow:0 14px 30px -10px rgba(124,140,255,.35),0 0 0 1px rgba(124,140,255,.25)}#emu-root .phone{position:relative}#emu-root .phone::before{content:"";position:absolute;top:11px;left:50%;transform:translateX(-50%);width:34%;height:5px;border-radius:9px;background:#000;z-index:2;opacity:.8}#emu-root .live{display:inline-block;width:7px;height:7px;border-radius:50%;background:var(--ok);margin-right:6px;box-shadow:0 0 0 0 rgba(52,211,153,.7);animation:emu-pulse 2s infinite}@keyframes emu-pulse{70%{box-shadow:0 0 0 7px rgba(52,211,153,0)}100%{box-shadow:0 0 0 0 rgba(52,211,153,0)}}#emu-root .grp{display:flex;gap:6px;flex-wrap:wrap;padding-top:10px;margin-top:10px;border-top:1px solid var(--line)}#emu-root .lib{display:flex;align-items:center;gap:12px;padding:11px 4px;border-bottom:1px solid var(--line)}#emu-root .lib:last-child{border:0}#emu-root .lib .ico{width:38px;height:38px;border-radius:10px;background:linear-gradient(135deg,#2b3350,#1a2036);display:grid;place-items:center;font-weight:700;color:var(--ac);flex:none}#emu-root .lib .nm{flex:1;min-width:0}#emu-root .lib .nm b{display:block;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}#emu-root .liblist{max-height:380px;overflow:auto}#emu-root .pick{max-height:170px;overflow:auto;border:1px solid var(--line2);border-radius:10px;padding:6px 10px;background:var(--bg2);margin-top:5px}#emu-root .pick label.chk{padding:5px 0;font-size:12.5px}#emu-root .task{margin-top:10px;font-size:12px;color:var(--mut);border-left:2px solid var(--ac);padding-left:10px}#emu-root #emu-toasts{position:fixed;right:20px;bottom:20px;display:flex;flex-direction:column;gap:8px;z-index:50}#emu-root .inst.dropping{border-color:var(--ac);box-shadow:0 0 0 2px var(--ac),0 18px 40px -16px rgba(124,140,255,.5)}#emu-root .inst.dropping::before{content:'Drop APK to install';position:absolute;inset:0;display:grid;place-items:center;background:rgba(10,12,18,.82);color:var(--ac2);font-weight:600;font-size:15px;z-index:5;pointer-events:none}#emu-root .toast{background:var(--panel2);border:1px solid var(--line2);border-left:3px solid var(--ac);border-radius:10px;padding:10px 14px;max-width:420px;box-shadow:var(--shadow);animation:emu-in .2s;white-space:pre-wrap;font-size:13px}#emu-root .toast.bad{border-left-color:var(--bad)}#emu-root .toast.ok{border-left-color:var(--ok)}#emu-root .modal{position:fixed;inset:0;background:rgba(3,5,9,.7);backdrop-filter:blur(4px);display:none;place-items:center;z-index:40;padding:16px}#emu-root .modal.on{display:grid}#emu-root .modal .card{width:min(560px,100%);max-height:94vh;overflow:auto}@media(max-width:820px){#emu-root .app{grid-template-columns:1fr}#emu-root aside.nav{position:static;height:auto;flex-direction:row;flex-wrap:wrap;padding:10px}#emu-root .nav .sp,#emu-root .hostbox,#emu-root .brand span{display:none}#emu-root .brand{padding:4px 8px}#emu-root main{padding:18px 16px}#emu-root .inst{grid-template-columns:110px 1fr}#emu-root .phone{width:110px}}`;
    emuRoot.appendChild(st);

    var st2 = document.createElement('style');
    st2.textContent = `
#emu-root .cards{display:grid!important;grid-template-columns:repeat(auto-fill,minmax(236px,1fr))!important;gap:14px!important}
#emu-root .bulk{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin:14px 0 14px;padding:10px 14px;border:1px solid var(--line);border-radius:12px;background:linear-gradient(180deg,var(--panel),var(--bg2));position:sticky;top:0;z-index:5}
#emu-root .bulk .sp{flex:1}
#emu-root .bulk .selall{display:flex;align-items:center;gap:8px;color:var(--mut);cursor:pointer;font-size:13px}
#emu-root .bulk .selcount{font-size:12px;color:var(--dim);padding:2px 8px;border-radius:999px;background:var(--bg)}
#emu-root .bulk button:disabled,#emu-root .acts button:disabled{opacity:.35;cursor:not-allowed}
#emu-root input[type=checkbox]{accent-color:#7c8cff;width:15px;height:15px;cursor:pointer}
#emu-root .inst2{position:relative;display:flex;flex-direction:column;gap:8px;padding:12px;border:1px solid var(--line);border-radius:16px;background:linear-gradient(180deg,var(--panel2),var(--panel));transition:border-color .15s,transform .15s,box-shadow .15s}
#emu-root .inst2:hover{border-color:var(--line2);transform:translateY(-2px);box-shadow:var(--shadow)}
#emu-root .inst2.run{border-color:rgba(52,211,153,.28)}
#emu-root .inst2.off{opacity:.82}
#emu-root .inst2 .pick{position:absolute;top:10px;left:10px;z-index:3;padding:5px;border-radius:8px;background:rgba(10,12,18,.7);backdrop-filter:blur(6px)}
#emu-root .inst2 .state{position:absolute;top:10px;right:10px;z-index:3;display:flex;align-items:center;gap:6px;font-size:11px;padding:3px 9px;border-radius:999px;background:rgba(10,12,18,.72);backdrop-filter:blur(6px);color:var(--mut)}
#emu-root .inst2 .state i{width:7px;height:7px;border-radius:50%;background:var(--dim)}
#emu-root .inst2 .state.on{color:var(--ok)}#emu-root .inst2 .state.on i{background:var(--ok);box-shadow:0 0 0 3px rgba(52,211,153,.18)}
#emu-root .inst2 .state.wait{color:var(--warn)}#emu-root .inst2 .state.wait i{background:var(--warn)}
#emu-root .inst2 .thumb{height:196px;border-radius:12px;background:#05070c;border:1px solid var(--line);display:flex;align-items:center;justify-content:center;overflow:hidden;cursor:default}
#emu-root .inst2.run .thumb{cursor:pointer}
#emu-root .inst2 .thumb img{height:100%;width:auto;max-width:100%;object-fit:contain;display:block}
#emu-root .inst2 .thumb span{color:var(--dim);font-size:12px}
#emu-root .inst2 .meta{display:flex;align-items:center;gap:8px}
#emu-root .inst2 .meta b{font-size:15px;color:var(--tx)}
#emu-root .inst2 .mdl{font-size:10.5px;letter-spacing:.04em;color:var(--ac);background:rgba(124,140,255,.12);padding:2px 7px;border-radius:6px}
#emu-root .inst2 .sub{font-size:11.5px;color:var(--dim);margin-top:-4px}
#emu-root .inst2 .use{display:flex;flex-direction:column;gap:4px}
#emu-root .inst2 .use .bar{height:5px;border-radius:99px;background:var(--bg);overflow:hidden}
#emu-root .inst2 .use .bar i{display:block;height:100%;border-radius:99px;background:var(--grad);transition:width .4s}
#emu-root .inst2 .use .bar i.hot{background:linear-gradient(90deg,#fbbf24,#f87171)}
#emu-root .inst2 .use span{font-size:11px;color:var(--mut)}
#emu-root .inst2 .acts{display:flex;gap:6px;align-items:center;margin-top:2px}
#emu-root .inst2 .acts .b{flex:1;justify-content:center}
#emu-root .inst2 .acts .b.ic,#emu-root .inst2 .acts summary{flex:0 0 36px;padding:0;justify-content:center}
#emu-root .proxybar{display:flex;align-items:center;gap:8px;padding:6px 8px;border:1px solid var(--line);border-radius:10px;background:var(--bg)}
#emu-root .proxybar .dot{width:7px;height:7px;border-radius:50%;background:var(--dim);flex:none}
#emu-root .proxybar .dot.ok{background:var(--ok);box-shadow:0 0 0 3px rgba(52,211,153,.18)}
#emu-root .proxybar .ptxt{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:11.5px;color:var(--mut);font-family:'JetBrains Mono',ui-monospace,monospace}
#emu-root .proxybar .b{flex:none}
#emu-root #emu-px_result{white-space:pre-wrap}
#emu-root .b.go{background:linear-gradient(135deg,#34d399,#4de1c1);color:#06241c;border-color:transparent;font-weight:600}
#emu-root .b.stop{background:rgba(248,113,113,.12);color:#fca5a5;border-color:rgba(248,113,113,.3)}
#emu-root .b.stop:hover{background:rgba(248,113,113,.2)}
#emu-root .b.warn{background:rgba(251,191,36,.08);color:#fcd34d;border-color:rgba(251,191,36,.25)}
#emu-root .b.warn:hover:not(:disabled){background:rgba(251,191,36,.16)}
#emu-root .inst2 details.more{position:relative;flex:0 0 36px}
#emu-root .inst2 details.more summary{list-style:none;cursor:pointer;display:flex;align-items:center;font-size:18px;line-height:1;height:100%}
#emu-root .inst2 details.more summary::-webkit-details-marker{display:none}
#emu-root .inst2 details.more[open] summary{background:var(--panel2);border-color:var(--ac)}
#emu-root .inst2 .menu{position:absolute;right:0;bottom:calc(100% + 8px);z-index:20;min-width:210px;display:flex;flex-direction:column;gap:2px;padding:6px;border-radius:12px;border:1px solid var(--line2);background:var(--panel);box-shadow:0 18px 40px -10px rgba(0,0,0,.8)}
#emu-root .inst2 .menu>button{all:unset;box-sizing:border-box;padding:7px 10px;border-radius:8px;font-size:13px;color:var(--tx);cursor:pointer}
#emu-root .inst2 .menu>button:hover{background:var(--panel2)}
#emu-root .inst2 .menu>button.dng{color:#fca5a5}
#emu-root .inst2 .menu hr{border:0;border-top:1px solid var(--line);margin:4px 0}
#emu-root .inst2 .menu .px{padding:4px}
#emu-root .inst2 .menu .nav3{display:flex;gap:6px;padding:4px}
#emu-root .inst2 .menu .nav3 button{all:unset;flex:1;text-align:center;padding:6px;border-radius:8px;border:1px solid var(--line);cursor:pointer}
#emu-root .inst2 .menu .nav3 button:hover{background:var(--panel2)}
#emu-root .inst2 .task{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:11px;color:var(--mut);border-left:2px solid var(--ac);padding-left:8px}
#emu-root .inst2 pre{max-height:140px;overflow:auto;font-size:11px;background:var(--bg);padding:8px;border-radius:8px;white-space:pre-wrap}
#emu-root .stats{display:grid!important;grid-template-columns:repeat(auto-fit,minmax(170px,1fr))!important;gap:12px!important}

#emu-root .app{display:block!important}
#emu-root .nav{display:flex!important;flex-direction:row!important;align-items:center!important;flex-wrap:wrap;gap:4px!important;position:static!important;width:auto!important;height:auto!important;max-height:none!important;padding:8px 6px!important;margin:0 0 12px!important;border:0!important;border-bottom:1px solid var(--line)!important;background:transparent!important;overflow:visible!important}
#emu-root .nav .brand{padding:0 14px 0 4px!important;margin:0!important}
#emu-root .nav button{white-space:nowrap}
#emu-root .nav button.on{background:rgba(124,140,255,.14)!important;box-shadow:inset 0 -2px 0 var(--ac)!important}
#emu-root .nav .sp{flex:1!important}
#emu-root .hostbox{display:flex!important;align-items:center;gap:12px;padding:6px 12px!important;margin:0!important;min-width:0;width:auto!important}
#emu-root .hostbox .bar{width:90px;flex:none}
#emu-root .hostbox .chips{display:flex;gap:6px;margin:0!important}
#emu-root main{max-width:none!important;padding:6px 8px 60px!important}
#emu-root .inst2 .acts2{display:flex;flex-wrap:wrap;gap:4px;margin-top:-2px}
#emu-root .inst2 .acts2 button{all:unset;box-sizing:border-box;display:inline-flex;align-items:center;gap:5px;padding:4px 9px;border-radius:8px;font-size:11.5px;color:var(--mut);cursor:pointer;background:var(--bg);border:1px solid var(--line)}
#emu-root .inst2 .acts2 button:hover{color:var(--tx);border-color:var(--ac);background:rgba(124,140,255,.1)}
#emu-root .inst2 .acts2 svg{width:13px;height:13px}
#emu-root .inst2 .acts2{gap:3px;flex-wrap:nowrap}
#emu-root .inst2 .acts2 button{padding:4px 7px;font-size:11px;gap:4px}
#emu-root .inst2 .acts2 svg{width:12px;height:12px}
#emu-root .nav{flex-wrap:nowrap!important}
#emu-root .nav .hostbox{margin-left:auto!important}
#emu-root,#emu-root .app,#emu-root main,#emu-root .cm-wrap,#emu-root #emu-mode-ig,#emu-root #emu-mode-miner{min-width:0!important;max-width:100%!important;overflow-x:clip}
#emu-root .top{flex-wrap:wrap!important;gap:12px!important}
#emu-root .top>div:first-child{min-width:0;flex:1 1 280px}
#emu-root .top .row{flex-wrap:wrap!important;margin:0!important;justify-content:flex-end}
#emu-root .top .search{min-width:0!important;width:min(240px,100%)}
#emu-root .stats{grid-template-columns:repeat(auto-fit,minmax(150px,1fr))!important}
#emu-root .cards{grid-template-columns:repeat(auto-fill,minmax(min(236px,100%),1fr))!important}
#emu-root .inst2{min-width:0;contain:layout style}
#emu-root .inst2 .acts{flex-wrap:wrap}
#emu-root .inst2 .acts .b{flex:1 1 auto;min-width:0;white-space:nowrap}
#emu-root .inst2 .acts2{flex-wrap:wrap!important}
#emu-root .inst2 .sub{overflow-wrap:anywhere}
#emu-root .bulk{overflow:visible}
#emu-root .nav{flex-wrap:wrap!important}
#emu-root .nav .hostbox{margin-left:0!important}
#emu-root .badge.b-warn{color:var(--warn);border-color:rgba(251,191,36,.35);background:rgba(251,191,36,.08)}
#emu-root .badge.b-lan{color:var(--ac2);border-color:rgba(77,225,193,.32);background:rgba(77,225,193,.08)}
#emu-root .badge.b-geo{color:#93c5fd;border-color:rgba(96,165,250,.35);background:rgba(96,165,250,.1);font-size:10px;padding:1px 6px}
dialog.emu-cfm{border:1px solid var(--line2);border-radius:16px;padding:0;background:linear-gradient(180deg,var(--panel2),var(--panel));color:var(--tx);box-shadow:0 24px 60px -12px rgba(0,0,0,.85);width:min(440px,calc(100vw - 32px));max-width:none}
dialog.emu-cfm:modal{overscroll-behavior:contain;margin:auto}
dialog.emu-cfm[open]{animation:emu-in .16s ease}
dialog.emu-cfm::backdrop{overflow:hidden;overscroll-behavior:contain;background:rgba(3,5,9,.76);backdrop-filter:blur(5px)}
#emu-root .cfm-in{padding:20px 22px;margin:0}
#emu-root .cfm-hd{display:flex;align-items:flex-start;gap:12px}
#emu-root .cfm-ic{width:38px;height:38px;border-radius:11px;display:grid;place-items:center;flex:none;background:rgba(124,140,255,.14);color:var(--ac);border:1px solid rgba(124,140,255,.28)}
#emu-root .cfm-ic.dng{background:rgba(248,113,113,.13);color:var(--bad);border-color:rgba(248,113,113,.3)}
#emu-root .cfm-ic.warn{background:rgba(251,191,36,.12);color:var(--warn);border-color:rgba(251,191,36,.3)}
#emu-root .cfm-title{margin:0;font-size:16px;font-weight:700;letter-spacing:-.01em;color:var(--tx)}
#emu-root .cfm-msg{margin:6px 0 0;font-size:13px;line-height:1.5;color:var(--mut);white-space:pre-line}
#emu-root .cfm-pills{display:flex;flex-wrap:wrap;gap:6px;margin-top:12px}
#emu-root .cfm-pill{font-size:11.5px;padding:3px 9px;border-radius:999px;background:var(--bg2);border:1px solid var(--line);color:var(--mut)}
#emu-root .cfm-pill.bad{color:#fca5a5;border-color:rgba(248,113,113,.3);background:rgba(248,113,113,.08)}
#emu-root .cfm-pill.ok{color:var(--ac2);border-color:rgba(77,225,193,.3);background:rgba(77,225,193,.08)}
#emu-root .cfm-ft{display:flex;justify-content:flex-end;gap:8px;margin-top:18px;padding-top:14px;border-top:1px solid var(--line)}
#emu-root .b.dng-fill{background:linear-gradient(135deg,#ef4444,#dc2626);border:0;color:#fff;font-weight:600}
#emu-root .b.dng-fill:hover{filter:brightness(1.1)}
#emu-root .b.warn-fill{background:linear-gradient(135deg,#f59e0b,#d97706);border:0;color:#1a1103;font-weight:600}
#emu-root .b.warn-fill:hover{filter:brightness(1.08)}
`;
    emuRoot.appendChild(st2);
    var wrap = document.createElement('div');
    wrap.innerHTML = `</head><body>
<svg width="0" height="0" style="position:absolute"><defs>
<symbol id="emu-i-phone" viewBox="0 0 24 24"><rect x="6" y="2" width="12" height="20" rx="3"/><path d="M11 18h2"/></symbol>
<symbol id="emu-i-plus" viewBox="0 0 24 24"><path d="M12 5v14M5 12h14"/></symbol>
<symbol id="emu-i-box" viewBox="0 0 24 24"><path d="M21 8l-9-5-9 5v8l9 5 9-5z"/><path d="M3 8l9 5 9-5M12 13v8"/></symbol>
<symbol id="emu-i-grid" viewBox="0 0 24 24"><rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/></symbol>
<symbol id="emu-i-down" viewBox="0 0 24 24"><path d="M12 4v11m0 0l-4-4m4 4l4-4M5 20h14"/></symbol>
<symbol id="emu-i-play" viewBox="0 0 24 24"><path d="M7 4l13 8-13 8z"/></symbol>
<symbol id="emu-i-stop" viewBox="0 0 24 24"><rect x="6" y="6" width="12" height="12" rx="2"/></symbol>
<symbol id="emu-i-re" viewBox="0 0 24 24"><path d="M20 12a8 8 0 10-2.5 5.8M20 5v5h-5"/></symbol>
<symbol id="emu-i-mon" viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="12" rx="2"/><path d="M8 20h8M12 16v4"/></symbol>
<symbol id="emu-i-link" viewBox="0 0 24 24"><path d="M10 14a5 5 0 007 0l3-3a5 5 0 00-7-7l-1 1M14 10a5 5 0 00-7 0l-3 3a5 5 0 007 7l1-1"/></symbol>
<symbol id="emu-i-log" viewBox="0 0 24 24"><path d="M5 5h14M5 10h14M5 15h9M5 20h6"/></symbol>
<symbol id="emu-i-trash" viewBox="0 0 24 24"><path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"/></symbol>
<symbol id="emu-i-back" viewBox="0 0 24 24"><path d="M15 5l-7 7 7 7"/></symbol>
<symbol id="emu-i-home" viewBox="0 0 24 24"><circle cx="12" cy="12" r="7"/></symbol>
<symbol id="emu-i-rec" viewBox="0 0 24 24"><rect x="6" y="6" width="12" height="12" rx="2"/></symbol>
<symbol id="emu-i-x" viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></symbol>
<symbol id="emu-i-hammer" viewBox="0 0 24 24"><path d="M14 4l6 6-3 3-6-6zM12 8L4 16l4 4 8-8"/></symbol>
<symbol id="emu-i-warn" viewBox="0 0 24 24"><path d="M12 9v4m0 4h.01M10.3 3.9L1.8 18.5A2 2 0 003.5 21.5h17a2 2 0 001.7-3L13.7 3.9a2 2 0 00-3.4 0z"/></symbol>
</defs></svg>

<div class="app">
<aside class="nav">
  <div class="brand"><div class="logo"><svg><use href="#emu-i-phone"/></svg></div><span>Redroid</span></div>
  <button data-v="instances" class="on"><svg><use href="#emu-i-grid"/></svg>Instances<span class="count" id="emu-c-inst">0</span></button>
  <button data-v="apps"><svg><use href="#emu-i-down"/></svg>Apps</button>
  <button data-v="images"><svg><use href="#emu-i-box"/></svg>Images &amp; GApps<span class="count" id="emu-c-img">0</span></button>
  <div class="sp"></div>
  <div class="hostbox"><div id="emu-hostmem">RAM</div><div class="bar"><i id="emu-membar" style="width:0"></i></div><div class="chips" id="emu-chips"></div></div>
</aside>

<main>
 <section class="view on" id="emu-v-instances">
  <div class="top"><div><h1>Instances</h1><div class="sub">Android containers running on this machine</div></div>
   <div class="row" style="margin:0;flex-wrap:nowrap"><input class="search" id="emu-q" type="text" name="emu-inst-filter-x9" autocomplete="off" readonly onfocus="this.removeAttribute('readonly')" data-lpignore="true" data-1p-ignore="true" data-form-type="other" autocapitalize="off" spellcheck="false" placeholder="Search instances…" oninput="EmuDash.refresh()"><button class="b dng" id="emu-stopall" onclick="EmuDash.stopAll()" title="Stop every running instance"><svg><use href="#emu-i-stop"/></svg>Stop all</button><button class="b pri" onclick="EmuDash.openCreate()"><svg><use href="#emu-i-plus"/></svg>New instance</button></div></div>
  <div class="stats" id="emu-stats"></div>
  <div class="bulk" id="emu-bulk">
   <label class="selall"><input type="checkbox" id="emu-selall"><span>Select all</span></label>
   <span class="selcount" id="emu-selcount">0 selected</span>
   <span class="sp"></span>
   <button class="b sm" data-bulk="start" title="Start the selected instances"><svg><use href="#emu-i-play"/></svg>Start</button>
   <button class="b sm" data-bulk="stop" title="Stop the selected instances"><svg><use href="#emu-i-stop"/></svg>Stop</button>
   <button class="b sm" data-bulk="restart" title="Restart the selected instances"><svg><use href="#emu-i-re"/></svg>Restart</button>
   <button class="b sm warn" data-bulk="reset" title="Wipe every app's data and turn the selected instances into NEW devices (model, fingerprint, MAC, serial, IMEI, SIM, ANDROID_ID, GAID)">Reset device</button>
   <button class="b sm" data-bulk="tune" title="Faster + lighter: no animations, capped background processes, 1.5 GB container cap">Speed up</button>
  </div>
  <div class="cards" id="emu-insts"></div>
 </section>

 <section class="view" id="emu-v-apps">
  <div class="top"><div><h1>Apps</h1><div class="sub">Install APKs and manage installed packages</div></div>
   <label style="min-width:220px">Target instance<select id="emu-target" onchange="EmuDash.loadApps()"></select></label></div>
  <div class="card" style="margin-bottom:18px"><h3><svg><use href="#emu-i-box"/></svg>App library
     <span class="muted" style="font-weight:400">newest APK / APKM files from ~/Downloads and ~/redroid-apps</span>
     <button class="b sm ic" style="margin-left:auto" onclick="EmuDash.loadLib()" title="Rescan"><svg><use href="#emu-i-re"/></svg></button></h3>
    <div class="row" style="margin:0 0 10px"><button class="b pri sm" onclick="EmuDash.quickIG()">Install latest Instagram</button><button class="b sm" onclick="EmuDash.installAllRunning()" id="emu-allbtn" hidden></button></div>
    <div class="liblist" id="emu-lib"><div class="muted">Scanning…</div></div></div>
  <div class="split">
   <div class="card"><h3><svg><use href="#emu-i-down"/></svg>Upload</h3>
    <div class="drop" id="emu-drop" onclick="document.getElementById('emu-file').click()"><svg><use href="#emu-i-down"/></svg><div><b>Drop files here</b> or click to browse</div><div class="muted">.apk · .apkm · .xapk · .apks (split bundles handled automatically)</div></div>
    <input id="emu-file" type="file" multiple hidden>
    <div class="queue" id="emu-queue" style="margin-top:12px"></div>
    <div class="row" style="margin-top:14px"><input id="emu-i_path" placeholder="…or a path on this machine, e.g. ~/Downloads/app.apkm" style="flex:1"><button class="b" onclick="EmuDash.installPath()">Install</button></div>
   </div>
   <div class="card"><h3><svg><use href="#emu-i-grid"/></svg>Installed apps <button class="b sm ic" style="margin-left:auto" onclick="EmuDash.loadApps()"><svg><use href="#emu-i-re"/></svg></button></h3>
    <div class="apps" id="emu-apps"><div class="muted">Select a running instance.</div></div></div>
  </div>
 </section>

 <section class="view" id="emu-v-images">
  <div class="top"><div><h1>Images &amp; GApps</h1><div class="sub">Local Redroid images and Google-apps image builder</div></div></div>
  <div class="split">
   <div class="card"><h3><svg><use href="#emu-i-box"/></svg>Local images</h3><div id="emu-imglist"></div></div>
   <div class="card"><h3><svg><use href="#emu-i-hammer"/></svg>Build a GApps image</h3>
    <div class="muted" style="margin-bottom:12px">Uses the community <b>redroid-script</b>. Needs git, lzip and network. The result appears as an image you can pick for new instances.</div>
    <div class="grid2">
     <label>GApps flavour<select id="emu-b_gapps"><option value="mindthegapps">MindTheGapps</option><option value="litegapps">liteGapps</option><option value="opengapps">OpenGapps</option></select></label>
     <label>Android<select id="emu-b_android"><option>13.0.0</option><option>12.0.0</option><option>11.0.0</option></select></label></div>
    <div class="row" style="margin:12px 0 4px;gap:18px"><label class="chk"><input id="emu-b_ndk" type="checkbox">ARM translation (libndk)</label><label class="chk"><input id="emu-b_magisk" type="checkbox">Magisk</label></div>
    <div class="row"><button class="b pri" id="emu-buildbtn" onclick="EmuDash.build()"><svg><use href="#emu-i-hammer"/></svg>Build image</button></div>
    <pre id="emu-buildlog" hidden></pre>
   </div>
  </div>
 </section>
</main></div>

<div class="modal" id="emu-modal"><div class="card">
 <h3>New instance <button class="b sm ic" style="margin-left:auto" onclick="EmuDash.closeCreate()"><svg><use href="#emu-i-x"/></svg></button></h3>
 <div class="grid2">
  <label>Name<input id="emu-n_name" placeholder="ig2"></label>
  <label>Image<select id="emu-n_image"></select></label>
 </div>
 <div id="emu-gappsnote" class="muted" style="margin:8px 0 0"></div>
 <div class="grid3" style="margin-top:12px">
  <label>Width<input id="emu-n_w" type="number" value="1080"></label>
  <label>Height<input id="emu-n_h" type="number" value="2400"></label>
  <label>DPI<input id="emu-n_dpi" type="number" value="409"></label>
  <label>FPS<input id="emu-n_fps" type="number" value="90"></label>
  <label>RAM limit (MB)<input id="emu-n_mem" type="number" value="4096"></label>
  <label>CPU limit<input id="emu-n_cpu" type="number" value="4"></label>
 </div>
 <label class="chk" style="margin-top:14px"><input id="emu-n_gpu" type="checkbox" checked>GPU mode: host <span class="muted">(recommended — guest mode renders on the CPU)</span></label>
  <div class="grid2" style="margin-top:12px">
   <label>SIM preset<select id="emu-n_preset"></select></label>
   <label>Device profile<select id="emu-n_device"></select></label>
  </div>
  <div class="muted" style="margin-top:6px">SIM + device IDs + display geometry sync automatically from Device profile.</div>
 <label style="margin-top:12px">Install apps after boot <span class="muted">(from your app library)</span></label>
 <div class="pick" id="emu-n_apps"><div class="muted">No app files found in ~/Downloads.</div></div>
 <div class="row" style="margin-top:18px;justify-content:flex-end"><button class="b" onclick="EmuDash.closeCreate()">Cancel</button><button class="b pri" id="emu-createbtn" onclick="EmuDash.createInst()">Create instance</button></div>
</div></div>
<div class="modal" id="emu-spoofModal"><div class="card" style="width:min(640px,100%)">
 <h3><span id="emu-sp_title">SIM / Device</span> <button class="b sm ic" style="margin-left:auto" onclick="EmuDash.closeSpoof()"><svg><use href="#emu-i-x"/></svg></button></h3>
 <div class="muted" id="emu-sp_note" style="margin-bottom:10px">LIVE props apply in seconds. IMEI / build / serial need <b>Recreate</b>.</div>
 <div class="grid3">
  <label>Country<select id="emu-sp_country"></select></label>
  <label>Carrier preset<select id="emu-sp_preset"></select></label>
  <label>Device<select id="emu-sp_device"></select></label>
 </div>
 <div class="grid3" style="margin-top:12px">
  <label>MCC<input id="emu-sp_mcc" maxlength="3"></label>
  <label>MNC<input id="emu-sp_mnc" maxlength="3"></label>
  <label>ISO<input id="emu-sp_iso" maxlength="2"></label>
  <label>Operator<input id="emu-sp_op"></label>
  <label>Network<input id="emu-sp_net"></label>
  <label>MSIN<input id="emu-sp_msin"></label>
  <label>IMSI (auto)<input id="emu-sp_imsi" disabled></label>
  <label>ICCID<input id="emu-sp_iccid"></label>
  <label>Phone (+E.164)<input id="emu-sp_phone"></label>
  <label>IMEI (BOOT)<input id="emu-sp_imei" maxlength="15"></label>
  <label>IMEI2 (BOOT)<input id="emu-sp_imei2" maxlength="15"></label>
  <label>Android ID (LIVE)<input id="emu-sp_aid" maxlength="16"></label>
  <label>Serial (BOOT)<input id="emu-sp_serial"></label>
  <label>Model (BOOT)<input id="emu-sp_model"></label>
  <label>Fingerprint (BOOT)<input id="emu-sp_fp"></label>
  <label>BT name (LIVE)<input id="emu-sp_bt"></label>
  <label>Device name (LIVE)<input id="emu-sp_dev"></label>
  <label>Timezone (LIVE)<input id="emu-sp_tz"></label>
  <label>Locale (LIVE)<input id="emu-sp_locale"></label>
  <label>Hostname<input id="emu-sp_host"></label>
 </div>
 <label class="chk" style="margin-top:10px" title="Derives an image carrying build.description/build.date (values with spaces cannot travel on the kernel cmdline). Fixes the 'redroid_x86_64-userdebug … test-keys' description and the stale build date."><input id="emu-sp_bake" type="checkbox" checked> Bake identity into image (fixes description + build date)</label>
 <div class="row" style="margin-top:14px"><button class="b pri" id="emu-sp_apply" onclick="EmuDash.applySpoof()">Apply live</button><button class="b" onclick="EmuDash.randomizeSpoof()">Randomize IDs</button><button class="b" onclick="EmuDash.verifySpoof()">Verify</button><button class="b dng" onclick="EmuDash.recreateSpoof()">Recreate (BOOT)</button></div>
 <pre id="emu-sp_log" hidden style="margin-top:10px"></pre>
 <div class="grid2" style="margin-top:14px">
  <label>SMS from<input id="emu-sp_smsfrom" placeholder="+15551234567"></label>
  <label>SMS text<input id="emu-sp_smstext" placeholder="Your code is 123456"></label>
 </div>
 <div class="row"><button class="b sm" onclick="EmuDash.sendSMS()">Inject SMS</button><button class="b sm" onclick="EmuDash.simCall()">Simulate call</button></div>
</div></div>
<div class="modal" id="emu-proxyModal"><div class="card" style="width:min(580px,100%)">
 <h3><span id="emu-px_title">Proxy</span> <button type="button" class="b sm ic" style="margin-left:auto" onclick="EmuDash.closeProxy()"><svg><use href="#emu-i-x"/></svg></button></h3>
 <div class="muted" id="emu-px_note" style="margin-bottom:12px">All app traffic egresses through this proxy only while connected from this UI.</div>
 <div class="grid2" style="margin-bottom:10px">
  <label for="emu-px_pool">Pick from Proxy Pool <span class="muted">(1-click)</span>
   <select id="emu-px_pool" onchange="EmuDash.pxPickPool()"></select>
  </label>
  <label for="emu-px_country">Proxy country <span class="muted">(exit geo)</span>
   <select id="emu-px_country" onchange="EmuDash.pxPickCountry()">
    <option value="">Default (as in credential)</option>
    <option value="IT">Italy (IT)</option>
    <option value="FR">France (FR)</option>
    <option value="US">United States (US)</option>
    <option value="GB">United Kingdom (GB)</option>
    <option value="DE">Germany (DE)</option>
    <option value="ES">Spain (ES)</option>
    <option value="NL">Netherlands (NL)</option>
    <option value="CA">Canada (CA)</option>
    <option value="AU">Australia (AU)</option>
    <option value="JP">Japan (JP)</option>
    <option value="BR">Brazil (BR)</option>
    <option value="custom">Custom ISO…</option>
   </select>
  </label>
 </div>
 <label id="emu-px_cc_wrap" hidden style="margin-bottom:10px">Custom 2-letter ISO code
  <input id="emu-px_country_custom" maxlength="2" placeholder="e.g. CH" autocomplete="off" autocorrect="off" autocapitalize="characters" spellcheck="false" style="text-transform:uppercase;max-width:120px" oninput="EmuDash.pxPickCountry()">
 </label>
 <label style="margin-bottom:10px">Quick paste <span class="muted">(host:port:user:pass or socks5://user:pass@host:port)</span>
  <input id="emu-px_paste" placeholder="paste line to auto-fill below…" autocomplete="off" autocorrect="off" autocapitalize="none" spellcheck="false" oninput="EmuDash.pxParsePaste(this.value)">
 </label>
 <div class="grid2">
  <label>Type<select id="emu-px_kind"><option value="http">HTTP</option><option value="socks5">SOCKS5</option></select></label>
  <label>Port<input id="emu-px_port" inputmode="numeric" placeholder="8080"></label>
 </div>
 <label style="margin-top:12px">Host<input id="emu-px_host" placeholder="proxy.example.com" autocomplete="off" autocorrect="off" autocapitalize="none" spellcheck="false"></label>
 <div class="grid2" style="margin-top:12px">
  <label>User <span class="muted">(optional)</span><input id="emu-px_user" autocomplete="off" autocorrect="off" autocapitalize="none" spellcheck="false"></label>
  <label>Password <span class="muted">(optional)</span><input id="emu-px_pass" type="password" autocomplete="new-password"></label>
 </div>
 <label class="chk" style="margin-top:10px"><input id="emu-px_sync_country" type="checkbox"> Also align SIM, ICCID, phone, timezone &amp; locale to proxy country</label>
 <pre id="emu-px_result" hidden style="margin-top:12px"></pre>
 <div class="row" style="margin-top:16px;flex-wrap:wrap;justify-content:flex-start">
  <button type="button" class="b pri" onclick="EmuDash.pxApply()">Apply &amp; connect</button>
  <button type="button" class="b" onclick="EmuDash.pxTest()">Test exit IP</button>
  <button type="button" class="b" onclick="EmuDash.pxSaved()">Load saved</button>
  <button type="button" class="b dng" onclick="EmuDash.proxyOff()">Disconnect</button>
 </div>
 <div class="muted" style="margin-top:10px;font-size:11.5px">Rewrites <span class="mono">-country-XX</span> / <span class="mono">-region-XX</span> before connecting when a country is chosen. Test checks upstream from the host without touching the device.</div>
</div></div>
<div class="modal" id="emu-labModal"><div class="card" style="width:min(640px,100%)">
 <h3><span id="emu-lb_title">Device Lab</span> <button class="b sm ic" style="margin-left:auto" onclick="EmuDash.closeLab()"><svg><use href="#emu-i-x"/></svg></button></h3>
 <div class="muted" style="margin-bottom:10px">Genymotion widgets, live — no recreate. Camera / fingerprint / sensors have no HAL in Redroid: Caps shows the truth.</div>
 <div class="row"><button class="b sm" onclick="EmuDash.loadCaps()">Check capabilities</button><span class="muted">test-keys · userdebug · su · camera/fp HAL</span></div>
 <pre id="emu-lb_caps" hidden style="margin-top:10px"></pre>
 <div class="grid2" style="margin-top:12px">
  <div><b>Battery</b><div class="row"><input id="emu-lb_bat" type="number" min="0" max="100" placeholder="0-100" style="width:90px"><button class="b sm" onclick="EmuDash.setBat(1)">Charge</button><button class="b sm" onclick="EmuDash.setBat(0)">Drain</button><button class="b sm" onclick="EmuDash.resetBat()">Reset</button></div></div>
  <div><b>Network</b><div class="row"><button class="b sm" onclick="EmuDash.netT('airplane')">Airplane</button><button class="b sm" onclick="EmuDash.netT('wifi')">WiFi</button><button class="b sm" onclick="EmuDash.netT('data')">Data</button></div></div>
 </div>
 <div class="grid2" style="margin-top:12px">
  <div><b>Location</b><div class="row"><input id="emu-lb_lat" placeholder="lat" style="width:90px"><input id="emu-lb_lon" placeholder="lon" style="width:90px"><button class="b sm pri" onclick="EmuDash.setLoc()">Set</button></div>
   <div class="row" style="margin-top:6px"><input id="emu-lb_route" placeholder="lat,lon;lat,lon;…" style="flex:1"><button class="b sm" onclick="EmuDash.startRoute()">Play</button><button class="b sm" onclick="EmuDash.stopRoute()">Stop</button></div>
   <div class="muted" id="emu-lb_locnote">Fused-location apps need a mock-location app.</div></div>
  <div><b>Display (live)</b><div class="row"><input id="emu-lb_w" type="number" placeholder="W" style="width:70px"><input id="emu-lb_h" type="number" placeholder="H" style="width:70px"><input id="emu-lb_dpi" type="number" placeholder="dpi" style="width:70px"><button class="b sm" onclick="EmuDash.setDisp()">Set</button><button class="b sm" onclick="EmuDash.resetDisp()">Reset</button></div></div>
 </div>
 <div class="grid2" style="margin-top:12px">
  <div><b>Dev tools</b><div class="row"><button class="b sm" onclick="EmuDash.devT('showTouches')">Touches</button><button class="b sm" onclick="EmuDash.devT('layoutBounds')">Bounds</button><button class="b sm" onclick="EmuDash.devT('overdraw')">Overdraw</button><button class="b sm" onclick="EmuDash.devT('dontKeepActivities')">NoKeep</button></div></div>
  <div><b>Root / Power</b><div class="row"><button class="b sm" onclick="EmuDash.setRoot(1)">adb root</button><button class="b sm" onclick="EmuDash.setRoot(0)">adb unroot</button><button class="b sm" onclick="EmuDash.setRes()">RAM/CPU</button></div>
   <div class="row" style="margin-top:6px"><input id="emu-lb_mem" type="number" placeholder="RAM MB" style="width:90px"><input id="emu-lb_cpu" type="number" step="0.5" placeholder="CPUs" style="width:80px"><button class="b sm" onclick="EmuDash.setResAll()" title="Apply these limits to every IG instance">All</button><button class="b sm" onclick="EmuDash.resDefaults()" title="Fill the host-derived recommended values">Auto</button></div><div class="muted" id="emu-lb_res" style="margin-top:4px"></div></div>
 </div>
 <div style="margin-top:12px"><b>Humanize</b> <span class="muted" id="emu-lb_hucounts"></span><div class="row"><input id="emu-lb_huc" type="number" value="10" title="contacts" style="width:70px"><input id="emu-lb_hul" type="number" value="15" title="calls" style="width:70px"><input id="emu-lb_hup" type="number" value="3" title="photos" style="width:70px"><button class="b sm pri" onclick="EmuDash.huSeed()">Seed contacts/calls/photos</button></div></div>
 <div style="margin-top:12px"><b>Screen record</b><div class="row"><button class="b sm pri" onclick="EmuDash.recStart()">Start</button><button class="b sm" onclick="EmuDash.recStop()">Stop + download</button><span class="muted" id="emu-lb_rec"></span></div></div>
 <pre id="emu-lb_log" hidden style="margin-top:10px"></pre>
</div></div>
<dialog id="emu-cfm" class="emu-cfm" closedby="any" aria-labelledby="emu-cfm-title" aria-describedby="emu-cfm-msg">
 <form method="dialog" class="cfm-in">
  <div class="cfm-hd">
   <div class="cfm-ic" id="emu-cfm-ic"><svg><use href="#emu-i-warn"/></svg></div>
   <div style="min-width:0;flex:1">
    <h3 class="cfm-title" id="emu-cfm-title">Confirm</h3>
    <p class="cfm-msg" id="emu-cfm-msg"></p>
   </div>
  </div>
  <div class="cfm-pills" id="emu-cfm-pills" hidden></div>
  <div class="cfm-ft">
   <button type="submit" value="cancel" class="b" autofocus>Cancel</button>
   <button type="submit" value="ok" class="b pri" id="emu-cfm-ok">Confirm</button>
  </div>
 </form>
</dialog>
<div id="emu-toasts"></div>`;
    while (wrap.firstChild) emuRoot.appendChild(wrap.firstChild);
    // ---- ported dashboard logic (scoped) ----

    const $=id=>emuRoot.querySelector('#'+CSS.escape('emu-'+id));
    const ic=n=>`<svg><use href="#emu-i-${n}"/></svg>`;
    const esc=s=>String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
    let insts=[],imgs=[];
    function toast(m,kind){const d=document.createElement('div');d.className='toast '+(kind||'');d.textContent=m;$('toasts').appendChild(d);setTimeout(()=>d.remove(),kind==='bad'?7000:4000)}
    const cfmDlg=$('cfm');
    if(cfmDlg&&!('closedBy' in HTMLDialogElement.prototype)){
      const outside=e=>{const r=cfmDlg.getBoundingClientRect();return e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom;};
      let downOut=false;
      cfmDlg.addEventListener('pointerdown',e=>{downOut=outside(e);});
      cfmDlg.addEventListener('pointerup',e=>{if(downOut&&outside(e))cfmDlg.close();});
    }
    let cfmLock=Promise.resolve(false);
    function confirmModal(opts){
      const o=opts||{};
      const next=cfmLock.then(()=>new Promise(resolve=>{
        if(!cfmDlg||typeof cfmDlg.showModal!=='function'){resolve(window.confirm(o.msg||o.title||'Confirm?'));return;}
        emuRoot.querySelectorAll('details.more[open]').forEach(d=>d.removeAttribute('open'));
        const tone=o.tone||'warn';
        const icBox=$('cfm-ic');if(icBox)icBox.className='cfm-ic '+(tone==='dng'?'dng':tone==='warn'?'warn':'');
        $('cfm-title').textContent=o.title||'Confirm action';
        $('cfm-msg').textContent=o.msg||'';
        const pBox=$('cfm-pills');
        const pills=Array.isArray(o.pills)?o.pills.filter(Boolean):[];
        pBox.hidden=!pills.length;
        pBox.innerHTML=pills.map(p=>{
          const cls=typeof p==='object'&&p.cls?(' '+p.cls):'';
          const txt=typeof p==='object'?p.text:p;
          return `<span class="cfm-pill${cls}">${esc(txt)}</span>`;
        }).join('');
        const okBtn=$('cfm-ok');
        okBtn.textContent=o.okText||'Confirm';
        okBtn.className='b '+(tone==='dng'?'dng-fill':tone==='warn'?'warn-fill':'pri');
        const onClose=()=>{
          const ok=cfmDlg.returnValue==='ok';
          cfmDlg.returnValue='';
          resolve(ok);
        };
        cfmDlg.addEventListener('close',onClose,{once:true});
        cfmDlg.returnValue='';
        cfmDlg.showModal();
      }));
      cfmLock=next.catch(()=>false);
      return next;
    }
    async function api(path,method='GET',body){
      const o={method};if(body!==undefined){o.headers={'Content-Type':'application/json'};o.body=JSON.stringify(body)}
      const r=await fetch('/api/emu/'+path,o);const j=await r.json().catch(()=>({}));
      if(!r.ok)throw new Error(j.error||r.statusText);return j}
    const act=async(fn,ok)=>{try{await fn();if(ok)toast(ok,'ok');await refresh()}catch(e){toast(e.message,'bad')}};

    emuRoot.querySelectorAll('.nav button').forEach(b=>b.onclick=()=>{
      emuRoot.querySelectorAll('.nav button').forEach(x=>x.classList.toggle('on',x===b));
      emuRoot.querySelectorAll('.view').forEach(v=>v.classList.toggle('on',v.id==='emu-v-'+b.dataset.v));
      if(b.dataset.v==='apps'){loadApps();loadLib()}if(b.dataset.v==='images')loadImages()});

    let sysDefaults=null;
    async function loadSys(){
      const s=await api('system');sysDefaults=s.defaults||null;const gb=n=>(n/2**30).toFixed(1),used=s.mem[0]-s.mem[1];
      $('hostmem').innerHTML=`RAM <b style="color:var(--tx)">${gb(used)}</b> / ${gb(s.mem[0])} GB · ${s.cpus} threads`;
      $('membar').style.width=(used/s.mem[0]*100)+'%';
      $('chips').innerHTML=`<span class="chip ${s.binder?'ok':''}">binder</span>`+Object.entries(s.tools).map(([k,v])=>`<span class="chip ${v?'ok':''}">${k}</span>`).join('')}

    async function loadImages(){
      imgs=await api('images');$('c-img').textContent=imgs.length;
      const cur=$('n_image').value;
      $('n_image').innerHTML=imgs.map(i=>`<option value="${esc(i.ref)}">${esc(i.ref.replace('redroid/redroid:',''))}${i.gapps?'  ·  GApps':''}</option>`).join('');
      if(cur)$('n_image').value=cur;updNote();
      $('imglist').innerHTML=imgs.map(i=>`<div class="imgrow"><div><b class="mono" style="font-size:13px">${esc(i.ref)}</b><div class="muted">${esc(i.size)}</div></div>${i.gapps?'<span class="badge g">GApps</span>':'<span class="badge">AOSP</span>'}</div>`).join('')||'<div class="muted">No images.</div>'}
    function updNote(){const i=imgs.find(x=>x.ref===$('n_image').value);
      $('gappsnote').innerHTML=i&&i.gapps?'<span class="badge g">GApps included</span> Play Store ready on first boot.':'Plain AOSP image, no Play Store. Build a GApps image in <b>Images &amp; GApps</b>.'}
    $('n_image').onchange=updNote;

    const fmtB=n=>n>=1048576?(n/1048576).toFixed(1)+' MB':Math.round((n||0)/1024)+' KB';
    let PX={holds:[],pool:[],saved:{}};
    const holdFor=serial=>(PX.holds||[]).find(x=>String(x.serial)===String(serial));
    // One compact line per instance; the editor lives in its own modal so it
    // cannot overflow the "..." menu (it was rendered stacked and clipped).
    function proxyBar(i){
      const h=holdFor(i.serial), sv=PX.saved&&PX.saved[i.name];
      const cc=(h&&h.country)||(sv&&sv.country)||'';
      const geoPill=cc?`<span class="badge b-geo" title="Pinned exit country">${esc(cc)}</span>`:'';
      const txt=h?`${h.kind||'http'} · ${h.host}${h.remote_port?':'+h.remote_port:''} · ${fmtB(h.bytes)}`
        :sv?(sv.host?`saved · ${sv.kind||'http'} ${sv.host}:${sv.port}`:`saved · pool ${sv.poolId}`)
        :'direct — no proxy';
      return `<div class="proxybar"><span class="dot ${h?'ok':''}"></span>${geoPill}<span class="ptxt" title="${esc(txt)}">${esc(txt)}</span><button type="button" class="b sm" onclick="EmuDash.openProxy('${esc(i.name)}','${esc(i.serial||'')}')">${h?'Edit':'Set proxy'}</button></div>`;
    }
    const SEL=new Set();let shotTick=0;let lastLayoutKey='';
    const memOf=i=>{const m=i.stats&&i.stats.mem&&i.stats.mem.match(/([\d.]+)\s*(\w+)\s*\/\s*([\d.]+)\s*(\w+)/);if(!m)return null;const mb=(v,u)=>parseFloat(v)*(/G/i.test(u)?1024:/K/i.test(u)?1/1024:1);return{used:mb(m[1],m[2]),cap:mb(m[3],m[4])}};
    const modelOf=i=>{const t=String(i.image||'').replace(/^.*:/,'').replace(/-[0-9a-f]{8}$/,'');return /latest|^\d/.test(t)?'stock':t.toUpperCase()};
    const netBadge=i=>{if(i.network==='redroid-lan')return '<span class="badge b-lan" title="Isolated redroid-lan (192.168.60.0/24)">LAN</span>';if(i.network==='bridge')return '<span class="badge b-warn" title="Docker default bridge (172.17.0.1 leak) — use Move to LAN in menu">bridge</span>';return ''};
    function card(i){
      const live=i.running&&i.adb,mem=memOf(i),pct=mem?Math.min(100,Math.round(mem.used/mem.cap*100)):0,n=esc(i.name);
      const state=live?'online':(i.running?'adb offline':'stopped');
      const needsLan=i.network==='bridge'||i.network==='default'||!i.gpu;
      return `<div class="card inst2 ${live?'run':i.running?'wait':'off'}" data-inst="${n}" data-running="${live?1:0}">
       <label class="pick" title="Select"><input type="checkbox" data-sel="${n}" ${SEL.has(i.name)?'checked':''}></label>
       <span class="state ${live?'on':i.running?'wait':''}"><i></i>${state}</span>
       <div class="thumb" ${live?`onclick="EmuDash.act(()=>EmuDash.api('instances/${n}/scrcpy','POST'),'Opening screen')" title="Open screen"`:''}>${live?`<img id="emu-shot-${n}" alt="">`:`<span>${i.running?'connecting…':'powered off'}</span>`}</div>
       <div class="meta"><b>${n}</b><span class="mdl">${esc(modelOf(i))}</span>${/gapps/.test(i.image)?'<span class="badge g">GApps</span>':''}${netBadge(i)}${i.conflict?'<span class="badge w" title="No serial: this host port is published by another container">No port</span>':''}</div>
       <div class="sub mono">${i.conflict?esc('port held by '+i.conflict):esc(i.serial||'—')}</div>
       <div class="use" title="${mem?Math.round(mem.used)+' MB of '+Math.round(mem.cap)+' MB':''}"><div class="bar"><i class="${pct>85?'hot':''}" style="width:${pct}%"></i></div><span class="mono">${mem?Math.round(mem.used)+' MB':'—'} · ${i.stats?esc(i.stats.cpu):'—'}</span></div>
       <div class="acts">
        ${i.running
          ?`<button class="b sm stop" onclick="EmuDash.act(()=>EmuDash.api('instances/${n}/stop','POST'),'Stopped ${n}')">${ic('stop')}Stop</button>`
          :`<button class="b sm go" onclick="EmuDash.act(()=>EmuDash.api('instances/${n}/start','POST'),'Starting ${n}')">${ic('play')}Start</button>`}
        <button class="b sm warn" ${live?'':'disabled'} title="Wipe every app's data and turn this instance into a NEW device (model, fingerprint, MAC, serial, IMEI, SIM, ANDROID_ID, GAID)" onclick="EmuDash.reset('${n}')">Reset</button>
        <details class="more"><summary class="b sm ic" title="More">⋯</summary><div class="menu">
          ${live?`<button onclick="EmuDash.harden('${n}')">Harden + persist boot</button>
          <button onclick="EmuDash.trustCheck('${n}')">Trust audit</button>`:''}
          ${needsLan?`<button onclick="EmuDash.recreateLan('${n}')">Upgrade to LAN + GPU</button>`:''}
          ${i.running?`<button onclick="EmuDash.act(()=>EmuDash.api('instances/${n}/connect','POST'),'adb connected')">Reconnect adb</button>
          <button onclick="EmuDash.act(()=>EmuDash.api('instances/${n}/tune','POST'),'Tuned ${n}')">Speed up</button>`:''}
          ${live?`<div class="nav3"><button class="ic" onclick="EmuDash.key('${n}','back')">${ic('back')}</button><button class="ic" onclick="EmuDash.key('${n}','home')">${ic('home')}</button><button class="ic" onclick="EmuDash.key('${n}','recents')">${ic('rec')}</button></div>`:''}
          <hr><button class="dng" onclick="EmuDash.del('${n}',0)">Remove</button><button class="dng" onclick="EmuDash.del('${n}',1)">Remove + data</button>
        </div></details>
       </div>
       <div class="acts2">
        ${live?`<button onclick="EmuDash.act(()=>EmuDash.api('instances/${n}/scrcpy','POST'),'Opening screen')">${ic('mon')}Screen</button>`:''}
        ${live?`<button onclick="EmuDash.harden('${n}')" title="Apply /proc, resetprop, battery, display, wlan0 + Magisk boot-persist">Harden</button>`:''}
        ${live?`<button onclick="EmuDash.trustCheck('${n}')" title="Inspect GMS/GSF, keystore, sensors, installer & hooks">Trust</button>`:''}
        ${i.running?`<button onclick="EmuDash.act(()=>EmuDash.api('instances/${n}/restart','POST'),'Restarting ${n}')">${ic('re')}Restart</button>`:''}
        <button onclick="EmuDash.logs('${n}')">${ic('log')}Logs</button>
        <button onclick="EmuDash.openSpoof('${n}')">SIM</button>
        <button onclick="EmuDash.openLab('${n}')">Lab</button>
       </div>
       ${proxyBar(i)}
       ${i.task&&!i.task.done?`<div class="task">${esc(i.task.lines[i.task.lines.length-1]||'')} <span class="live"></span></div>`:''}
       <pre id="emu-log-${n}" hidden></pre>
      </div>`}
    function syncSel(){
      const names=new Set(insts.map(i=>i.name));[...SEL].forEach(n=>{if(!names.has(n))SEL.delete(n)});
      const c=$('selcount');if(c)c.textContent=SEL.size+' selected';
      const all=$('selall');if(all){all.checked=insts.length>0&&SEL.size===insts.length;all.indeterminate=SEL.size>0&&SEL.size<insts.length}
      emuRoot.querySelectorAll('[data-bulk]').forEach(b=>b.disabled=!SEL.size)}
    async function pool(items,n,fn){const out=[];let k=0;await Promise.all(Array.from({length:Math.min(n,items.length)},async()=>{while(k<items.length){const it=items[k++];try{out.push({ok:true,v:await fn(it)})}catch(e){out.push({ok:false,e})}}}));return out}
    async function bulk(kind){
      const names=[...SEL];if(!names.length)return toast('Select instances first','bad');
      const map={start:['Start','POST'],stop:['Stop','POST'],restart:['Restart','POST'],reset:['Reset device on','POST'],tune:['Speed up','POST']};
      const path={start:'start',stop:'stop',restart:'restart',reset:'reset',tune:'tune'}[kind];
      if(kind==='reset'||kind==='stop'||kind==='restart'){
        const nLabel=`${names.length} instance${names.length>1?'s':''} (${names.slice(0,5).join(', ')}${names.length>5?'…':''})`;
        const ok=await confirmModal(kind==='reset'
          ?{title:`Reset ${names.length} device${names.length>1?'s':''}?`,
            msg:`Wipes every app (IG, browsers, WARP, GMS/GAID) on ${nLabel} and generates fresh device identities.`,
            pills:[{text:'Wipes app data',cls:'bad'},{text:'New model, IMEI, MAC, SIM'},{text:'~2–3 min each'}],
            okText:`Reset ${names.length} device${names.length>1?'s':''}`,tone:'warn'}
          :{title:`${map[kind][0]} ${names.length} instance${names.length>1?'s':''}?`,
            msg:`Target: ${nLabel}`,
            pills:[kind==='stop'?'Pauses running containers':'Reboots containers + re-applies props'],
            okText:`${map[kind][0]} ${names.length}`,tone:kind==='stop'?'dng':'warn'});
        if(!ok)return;
      }
      toast(`${map[kind][0]} ${names.length}…`);
      const res=await pool(names,3,n=>api(`instances/${n}/${path}`,'POST',{}));
      const bad=res.filter(r=>!r.ok);
      toast(bad.length?`${res.length-bad.length}/${res.length} done — ${bad[0].e.message}`:`Done: ${names.length} instance${names.length>1?'s':''}`,bad.length?'bad':'ok');
      refresh()}
    async function reset(n){
      const ok=await confirmModal({
        title:`Reset ${n}?`,
        msg:'Every app loses its data (IG, browsers, WARP, GMS/GAID) and the device receives a brand new fingerprint, MAC, serial, IMEI, SIM, ANDROID_ID and GAID.',
        pills:[{text:'Wipes app data',cls:'bad'},{text:'Bakes identity image'},{text:'~2–3 min + reboot'}],
        okText:'Reset device',tone:'warn'});
      if(!ok)return;
      act(async()=>{const r=await api(`instances/${n}/reset`,'POST',{});toast(`${n}: new ${r.model||'device'} — ${r.wiped} app(s) wiped`,'ok')});
    }
    emuRoot.addEventListener('change',e=>{const t=e.target;
      if(t.dataset&&t.dataset.sel!==undefined){t.checked?SEL.add(t.dataset.sel):SEL.delete(t.dataset.sel);syncSel()}
      else if(t.id==='emu-selall'){SEL.clear();if(t.checked)insts.forEach(i=>SEL.add(i.name));emuRoot.querySelectorAll('[data-sel]').forEach(c=>c.checked=SEL.has(c.dataset.sel));syncSel()}});
    emuRoot.addEventListener('click',e=>{const b=e.target.closest&&e.target.closest('[data-bulk]');if(b&&!b.disabled)bulk(b.dataset.bulk)});
    function emuVisible(){var p=emuRoot.closest('.view-panel');return !!(p&&p.classList.contains('active'));}
    async function refresh(){
      if(!emuVisible())return;
      // Coin Miner instances (Emulator -> Coin Miner) are a separate fleet: the
      // server already excludes them (server/emu/fleet.js), this keeps them out
      // of the IG Creator pane even if a route ever hands one over.
      try{
        const [rawInsts,pxData]=await Promise.all([api('instances'),api('proxy').catch(()=>({holds:[],pool:[],saved:{}}))]);
        insts=(rawInsts||[]).filter(i=>!i.miner&&!/^cm-/.test(i.name||''));
        PX=pxData||{holds:[],pool:[],saved:{}};
      }catch(e){return toast(e.message,'bad')}
      $('c-inst').textContent=insts.length;{const sb=$('stopall');if(sb)sb.disabled=!insts.some(i=>i.running)}
      const run=insts.filter(i=>i.running).length,gp=insts.filter(i=>/gapps/.test(i.image)).length;
      const mem=insts.reduce((a,i)=>{const m=i.stats&&i.stats.mem.split(' / ')[0].match(/([\d.]+)(\w+)/);return m?a+parseFloat(m[1])*(/G/.test(m[2])?1024:/K/.test(m[2])?1/1024:1):a},0);
      $('stats').innerHTML=`<div class="tile"><div class="l">${ic('grid')}Total instances</div><div class="v">${insts.length}</div></div>
       <div class="tile o"><div class="l">${ic('play')}Running</div><div class="v">${run}<small>/ ${insts.length}</small></div></div>
       <div class="tile g"><div class="l">${ic('box')}With GApps</div><div class="v">${gp}</div></div>
       <div class="tile w"><div class="l">${ic('mon')}Container RAM</div><div class="v">${(mem/1024).toFixed(1)}<small>GB</small></div></div>`;
      const q=($('q').value||'').toLowerCase();
      const shown=insts.filter(i=>!q||i.name.toLowerCase().includes(q)||i.image.toLowerCase().includes(q));
      const layoutKey=JSON.stringify(shown.map(i=>[i.name,i.running,i.adb,i.image,i.port,i.conflict,i.network,i.gpu,(holdFor(i.serial)||{}).host,(holdFor(i.serial)||{}).country,(PX.saved&&PX.saved[i.name]||{}).host,(PX.saved&&PX.saved[i.name]||{}).poolId,(PX.saved&&PX.saved[i.name]||{}).country,i.task&&!i.task.done?i.task.lines[i.task.lines.length-1]:'']));
      const hasOpenMenu=!!emuRoot.querySelector('details.more[open]');
      if(layoutKey!==lastLayoutKey&&!hasOpenMenu){
        lastLayoutKey=layoutKey;
        const open=new Set([...emuRoot.querySelectorAll('pre[id^=emu-log-]:not([hidden])')].map(p=>p.id));
        const keep={};open.forEach(id=>keep[id]=emuRoot.querySelector('#'+id).textContent);
        $('insts').innerHTML=shown.length?shown.map(card).join(''):`<div class="empty" style="grid-column:1/-1">${ic('phone')}<div><b>No instances yet</b></div><div class="muted">Create your first Android instance to get started.</div><div class="row" style="justify-content:center;margin-top:14px"><button class="b pri" onclick="EmuDash.openCreate()">${ic('plus')}New instance</button></div></div>`;
        Object.entries(keep).forEach(([id,t])=>{const p=emuRoot.querySelector('#'+id);if(p){p.textContent=t;p.hidden=false}});
      } else {
        shown.forEach(i=>{
          const c=emuRoot.querySelector(`[data-inst="${CSS.escape(i.name)}"]`);if(!c)return;
          const mem2=memOf(i),pct=mem2?Math.min(100,Math.round(mem2.used/mem2.cap*100)):0;
          const bar=c.querySelector('.use .bar i'),sp=c.querySelector('.use span');
          if(bar){bar.style.width=pct+'%';bar.classList.toggle('hot',pct>85)}
          if(sp){sp.textContent=`${mem2?Math.round(mem2.used)+' MB':'—'} · ${i.stats?i.stats.cpu:'—'}`}
        });
      }
      const opts=insts.filter(i=>i.running).map(i=>`<option>${esc(i.name)}</option>`).join('');
      const c=$('target').value;$('target').innerHTML=opts;if(c)$('target').value=c;
      syncSel();
      // thumbnails are the costly part (one adb screencap each): at most 3 at a time, every 3rd refresh, only cards on screen
      shotTick=(shotTick+1)%3;
      if(shotTick===1){const vis=insts.filter(i=>{const c=emuRoot.querySelector(`[data-inst="${i.name}"]`);if(!(i.running&&i.adb&&c))return false;const r=c.getBoundingClientRect();return r.bottom>0&&r.top<innerHeight});pool(vis,3,i=>new Promise(res=>{const el=$('emu-shot-'+i.name);if(!el)return res();el.onload=el.onerror=()=>res();el.src=`/api/emu/instances/${i.name}/screenshot?t=${Date.now()}`}))}}
    async function stopAll(){
      const run=insts.filter(i=>i.running);
      if(!run.length)return toast('No running instances','bad');
      const ok=await confirmModal({
        title:`Stop all ${run.length} running instance${run.length>1?'s':''}?`,
        msg:`Active containers: ${run.map(i=>i.name).join(', ')}`,
        pills:[{text:'/data preserved',cls:'ok'},{text:'Detaches active proxies'}],
        okText:`Stop ${run.length} instance${run.length>1?'s':''}`,tone:'dng'});
      if(!ok)return;
      const btn=$('stopall');btn.disabled=true;toast(`Stopping ${run.length}…`);
      const res=await Promise.allSettled(run.map(i=>api(`instances/${i.name}/stop`,'POST')));
      const bad=res.filter(r=>r.status==='rejected');
      btn.disabled=false;
      toast(bad.length?`Stopped ${run.length-bad.length}/${run.length} — ${bad[0].reason.message}`:`Stopped ${run.length}`,bad.length?'bad':'ok');
      refresh()}
    let pxName='', pxSerial='';
    const pxEl=k=>{const e=document.getElementById('emu-px_'+k);return e?e.value.trim():''};
    const pxSet=(k,v)=>{const e=document.getElementById('emu-px_'+k);if(e)e.value=(v===undefined||v===null)?'':v};
    const pxCountry=()=>{
      const sel=pxEl('country');
      if(sel==='custom')return pxEl('country_custom').replace(/[^a-zA-Z]/g,'').toUpperCase().slice(0,2);
      return sel.replace(/[^a-zA-Z]/g,'').toUpperCase().slice(0,2);
    };
    function setPxCountry(cc){
      const v=String(cc||'').replace(/[^a-zA-Z]/g,'').toUpperCase().slice(0,2);
      const sel=document.getElementById('emu-px_country');
      const wrap=document.getElementById('emu-px_cc_wrap');
      if(!sel)return;
      if(!v){sel.value='';if(wrap)wrap.hidden=true;pxSet('country_custom','');return;}
      const has=[...sel.options].some(o=>o.value===v);
      if(has){sel.value=v;if(wrap)wrap.hidden=true;pxSet('country_custom','');}
      else{sel.value='custom';if(wrap)wrap.hidden=false;pxSet('country_custom',v);}
    }
    function pxPickCountry(){
      const sel=document.getElementById('emu-px_country');
      const wrap=document.getElementById('emu-px_cc_wrap');
      if(wrap&&sel)wrap.hidden=sel.value!=='custom';
      if(pxEl('pool'))pxPickPool();
    }
    const pxSpec=()=>({kind:pxEl('kind'),host:pxEl('host'),port:pxEl('port'),user:pxEl('user'),pass:pxEl('pass'),country:pxCountry()});
    const pxResult=txt=>{const el=document.getElementById('emu-px_result');if(!el)return;el.hidden=!txt;el.textContent=txt||''};
    function populatePoolSelect(){
      const sel=document.getElementById('emu-px_pool');if(!sel)return;
      const poolList=(PX&&PX.pool)||[];
      let html='<option value="">— manual entry —</option><option value="auto">⚡ Auto (best ready pool proxy)</option>';
      poolList.forEach(p=>{
        const mb=(((p.stats||{}).bytes)||0)/1048576;
        const st=(p.cooldown_left?'COOLING '+Math.ceil(p.cooldown_left/60)+'m':(p.status||'unknown').toUpperCase());
        const geo=p.country?(' · '+p.country):'';
        html+=`<option value="${esc(p.id)}">${esc(st)}${esc(geo)} · ${esc(p.host)}:${esc(p.port)} · ${mb.toFixed(1)} MB</option>`;
      });
      sel.innerHTML=html;
    }
    function pxPickPool(){
      const pid=pxEl('pool');
      if(!pid){pxResult('');return;}
      const cc=pxCountry();
      const row=(PX.pool||[]).find(p=>p.id===pid);
      pxSet('host','');pxSet('port','');pxSet('user','');pxSet('pass','');
      if(row){
        const exitTxt=cc?`pinned exit ${cc}`:(row.country?`credential geo ${row.country}`:'credential default');
        pxResult(`Selected pool proxy ${row.id}: ${row.host}:${row.port} (${row.status||'unknown'}, ${exitTxt})\nClick Apply & connect to attach (pool credentials used automatically).`);
      } else if(pid==='auto'){
        pxResult(`Auto mode will pick the highest-scoring ready proxy from your pool${cc?` pinned to ${cc}`:''}.`);
      }
    }
    function pxParsePaste(raw){
      const s=String(raw||'').trim();if(!s)return;
      let kind='http',rest=s;
      const sch=rest.match(/^(https?|socks5h?):\/\/(.+)$/i);
      if(sch){kind=/^socks5/i.test(sch[1])?'socks5':'http';rest=sch[2];}
      const syncGeo=u=>{const m=String(u||'').match(/-(?:country|region)-([A-Za-z]{2})\b/i);if(m&&!pxCountry())setPxCountry(m[1]);};
      if(rest.includes('@')){
        const [cred,hp]=rest.split('@',2);const [u,p]=cred.split(':',2);const [h,pt]=hp.split(':',2);
        if(h&&pt){pxSet('kind',kind);pxSet('host',h);pxSet('port',pt);pxSet('user',u||'');pxSet('pass',p||'');pxSet('pool','');syncGeo(u);return;}
      }
      const parts=rest.split(':');
      if(parts.length>=2&&/^\d+$/.test(parts[1])){
        pxSet('kind',kind);pxSet('host',parts[0]);pxSet('port',parts[1]);
        pxSet('user',parts[2]||'');pxSet('pass',parts.slice(3).join(':')||'');pxSet('pool','');syncGeo(parts[2]||'');
      }
    }
    function populateProxyCountries(){
      const sel=document.getElementById('emu-px_country');if(!sel)return;
      const list=spoofPresets&&spoofPresets.countries;
      if(!Array.isArray(list)||!list.length)return;
      const prev=sel.value;
      sel.innerHTML='<option value="">Default (as in credential)</option>'
        +list.map(c=>`<option value="${esc(String(c.iso||'').toUpperCase())}">${esc(c.name)} (${esc(String(c.iso||'').toUpperCase())})</option>`).join('')
        +'<option value="custom">Custom ISO…</option>';
      if(prev)sel.value=prev;
    }
    async function openProxy(name,serial){
      pxName=name;pxSerial=serial||'';
      document.getElementById('emu-px_title').textContent='Proxy · '+name;
      pxResult('');pxSet('paste','');
      if(!(spoofPresets&&spoofPresets.countries&&spoofPresets.countries.length)){
        try{Object.assign(spoofPresets,await api('spoof/presets'))}catch{}
      }
      populatePoolSelect();
      populateProxyCountries();
      const sv=PX.saved&&PX.saved[name];
      const h=serial?holdFor(serial):null;
      const cc=(h&&h.country)||(sv&&sv.country)||'';
      setPxCountry(cc);
      if(sv&&sv.poolId){pxSet('pool',sv.poolId);pxPickPool();}
      else if(sv){pxSet('pool','');pxSet('kind',sv.kind||'http');pxSet('host',sv.host);pxSet('port',sv.port);pxSet('user',sv.user);pxSet('pass',sv.pass||'')}
      else if(h){pxSet('pool','');pxSet('kind',h.kind||'http');pxSet('host',h.host);pxSet('port',h.remote_port||'');pxSet('user','');pxSet('pass','')}
      else {pxSet('pool','');pxSet('kind','http');pxSet('host','');pxSet('port','8080');pxSet('user','');pxSet('pass','')}
      const ccNote=cc?` <span class="badge b-geo">${esc(cc)}</span>`:'';
      const badge=h?`<span class="badge on"><span class="live"></span>connected</span>${ccNote} egress is live through this proxy.`
        :sv?`<span class="badge">saved</span>${ccNote} click Apply &amp; connect to attach it to the emulator.`
        :'No proxy — the device currently uses this computer\'s IP.';
      document.getElementById('emu-px_note').innerHTML=badge;
      document.getElementById('emu-proxyModal').classList.add('on');
    }
    const closeProxy=()=>document.getElementById('emu-proxyModal').classList.remove('on');
    const pxTest=async()=>{
      const pid=pxEl('pool');
      const country=pxCountry();
      const spec=pxSpec();
      if(!pid&&!spec.host){toast('Select a pool proxy or enter a host','bad');return}
      pxResult(`testing${country?(' ('+country+' exit)'):''}…`);
      try{
        const payload=pid?{proxyId:pid,country}:{proxy:spec,country};
        const r=await api('proxy/test','POST',payload);
        const geo=[r.country,r.city].filter(Boolean).join(' · ');
        pxResult(r.ok?(`exit IP  ${r.ip}${geo?' ('+geo+')':''}\n${r.kind}${r.requested_country?' · pinned '+r.requested_country:''} · ${r.ms} ms`):('failed: '+(r.error||r.status||'no route')));
        toast(r.ok?`Proxy works — ${r.ip}${r.country?' ('+r.country+')':''}`:'Proxy failed',r.ok?'ok':'bad');
      }catch(e){pxResult('failed: '+e.message);toast(e.message,'bad')}
    };
    const pxSaved=()=>{const sv=PX.saved&&PX.saved[pxName];if(!sv){toast('No saved proxy for this instance','bad');return}
      setPxCountry(sv.country||'');
      if(sv.poolId){pxSet('pool',sv.poolId);pxPickPool();}
      else{pxSet('pool','');pxSet('kind',sv.kind||'http');pxSet('host',sv.host);pxSet('port',sv.port);pxSet('user',sv.user);pxSet('pass',sv.pass||'');}
      toast('Loaded saved proxy','ok')};
    const pxApply=async()=>{
      const pid=pxEl('pool');
      const country=pxCountry();
      const spec=pxSpec();
      const syncCountry=!!(document.getElementById('emu-px_sync_country')||{}).checked;
      if(!pid&&!spec.host){toast('Select a pool proxy or enter Host','bad');return}
      try{
        const payload=pid?{serial:pxSerial,name:pxName,proxyId:pid,country,syncCountry}:{serial:pxSerial,name:pxName,proxy:spec,country,syncCountry};
        const r=await api('proxy/connect','POST',payload);
        if(r.error||(r.connected===false&&!r.saved))throw new Error(r.error||'proxy not connected');
        if(r.saved&&!r.connected){
          pxResult((r.note||'Saved for next start.')+(r.country?`\nexit ${r.country}`:''));
          toast('Proxy saved (auto-attaches on start)','ok');
          await refresh();
          return;
        }
        const cTag=r.country?` · exit ${r.country}`:'';
        const syncTag=r.countrySynced?` · SIM/tz -> ${r.countrySynced.toUpperCase()}`:'';
        pxResult('connected'+cTag+syncTag+'\nrelay :'+r.port+' → '+r.host+':'+(r.remote_port||spec.port||'')+'\n'+(r.kind||'http'));
        toast('Proxy attached: '+(r.kind||'http')+' '+r.host+cTag,'ok');
        await refresh();
      }catch(e){pxResult('failed: '+e.message);toast(e.message,'bad')}
    };
    const proxyOff=async()=>{
      try{await api('proxy/disconnect','POST',{serial:pxSerial,name:pxName});pxResult('');toast('Proxy disconnected','ok');closeProxy();await refresh()}
      catch(e){toast(e.message,'bad')}
    };
    const key=(n,k)=>act(()=>api(`instances/${n}/input`,'POST',{key:k}));
    async function del(n,d){
      const ok=await confirmModal(d
        ?{title:`Delete ${n} and its data?`,
          msg:`Removes container ${n} AND permanently erases its /data volume, apps, accounts, and sessions.`,
          pills:[{text:'Permanent data loss',cls:'bad'},{text:'Removes container'}],
          okText:'Remove + delete data',tone:'dng'}
        :{title:`Remove container ${n}?`,
          msg:`Removes container ${n}. Its /data folder on disk is kept so a new instance can reuse it.`,
          pills:[{text:'/data kept on disk',cls:'ok'},{text:'Removes container'}],
          okText:'Remove container',tone:'dng'});
      if(!ok)return;
      act(()=>api(`instances/${n}?data=${d}`,'DELETE'),'Removed');
    }
    async function logs(n){const el=$('log-'+n);if(!el.hidden){el.hidden=true;return}try{el.textContent=(await api(`instances/${n}/logs`)).log||'(empty)';el.hidden=false}catch(e){toast(e.message,'bad')}}
    async function harden(n){
      const el=$('log-'+n);toast(`Hardening ${n}…`);
      try{const r=await api(`instances/${n}/realism`,'POST',{});if(el){el.hidden=false;el.textContent='HARDEN:\n'+JSON.stringify(r.applied||r,null,2)}toast(`${n} hardened + boot-persisted`,'ok')}catch(e){toast(e.message,'bad')}
    }
    async function trustCheck(n){
      const el=$('log-'+n);if(el){el.hidden=false;el.textContent='Running trust audit…';}
      try{const r=await api(`instances/${n}/trust`);if(el)el.textContent='TRUST:\n'+JSON.stringify({verdict:r.verdict,blockers:r.blockers,gsf_id:r.gsf_id,licensing:r.licensing,hooks:(r.hooks||{}).hooks},null,2);
        const blk=(r.blockers||[]).length;toast(blk?`${n}: ${blk} trust blocker(s)`:`${n}: trust OK`,blk?'bad':'ok')}catch(e){if(el)el.textContent='Error: '+e.message;toast(e.message,'bad')}
    }
    async function recreateLan(n){
      const ok=await confirmModal({
        title:`Upgrade ${n} to redroid-lan + GPU?`,
        msg:`Recreates ${n} onto isolated redroid-lan (192.168.60.0/24) with host /dev/dri GPU passthrough.`,
        pills:[{text:'/data preserved',cls:'ok'},{text:'Removes 172.17.0.1 bridge tell'},{text:'~15s reboot'}],
        okText:'Upgrade LAN + GPU',tone:'warn'});
      if(!ok)return;
      toast(`Upgrading ${n}…`);
      try{const r=await api(`instances/${n}/recreate`,'POST',{bake:true,start:true});toast(r.note||`${n} upgraded`,'ok');await refresh()}catch(e){toast(e.message,'bad')}
    }

    let spoofPresets={presets:[],devices:[],defaults:null};
    function syncCreateDevice(){
      const dev=(spoofPresets.devices||[]).find(d=>d.id===$('n_device').value);
      if(!dev)return;
      if(dev.width)$('n_w').value=dev.width;
      if(dev.height)$('n_h').value=dev.height;
      if(dev.dpi)$('n_dpi').value=dev.dpi;
      if(dev.fps)$('n_fps').value=Math.max(60,dev.fps);
    }
    $('n_device').onchange=syncCreateDevice;
    async function loadSpoofMeta(){
      try{spoofPresets=await api('spoof/presets')}catch{return}
      $('n_preset').innerHTML=spoofPresets.presets.map(p=>`<option value="${esc(p.id)}">${esc(p.label)}</option>`).join('');
      $('n_device').innerHTML=spoofPresets.devices.map(d=>`<option value="${esc(d.id)}">${esc(d.label)}</option>`).join('');
      syncCreateDevice();
    }
    function nextFreeName(){
      const used=new Set(insts.map(i=>i.name));
      for(let k=1;k<100;k++){const c='ig'+k;if(!used.has(c))return c;}
      return 'ig1';
    }
    function openCreate(){
      if(!$('n_name').value.trim())$('n_name').value=nextFreeName();
      if(sysDefaults){$('n_mem').value=sysDefaults.memMb||4096;$('n_cpu').value=sysDefaults.cpus||4;}
      loadImages();loadLib();loadSpoofMeta();$('modal').classList.add('on');$('n_name').focus();
    }
    function closeCreate(){$('modal').classList.remove('on')}
    async function createInst(){
      const b=$('createbtn');b.disabled=true;
      try{
        const pre=spoofPresets.presets.find(x=>x.id===$('n_preset').value);
        const dev=spoofPresets.devices.find(x=>x.id===$('n_device').value);
        let spoof=null;
        if(pre||dev){
          spoof={sim:{},build:{},ids:{},locale:{}};
          if(pre){Object.assign(spoof.sim,{mcc:pre.mcc,mnc:pre.mnc,operator:pre.operator,network:pre.network,iso:pre.iso})}
          if(dev){Object.assign(spoof.build,{brand:dev.brand,manufacturer:dev.manufacturer,model:dev.model,device:dev.device,product:dev.product,hardware:dev.hardware,fingerprint:dev.fingerprint})}
        }
        await api('instances','POST',{name:$('n_name').value.trim(),image:$('n_image').value,width:$('n_w').value,height:$('n_h').value,dpi:$('n_dpi').value,fps:$('n_fps').value,memory:$('n_mem').value,cpus:$('n_cpu').value,gpuHost:$('n_gpu').checked,apps:[...emuRoot.querySelectorAll('#emu-n_apps input:checked')].map(x=>x.value),spoof});
        toast('Instance created. Booting takes ~15s','ok');closeCreate();$('n_name').value='';await refresh()}
      catch(e){toast(e.message,'bad')}finally{b.disabled=false}}
    document.addEventListener('keydown',e=>{if(e.key==='Escape')closeCreate()});

    async function build(){
      try{await api('build','POST',{gapps:$('b_gapps').value,android:$('b_android').value,ndk:$('b_ndk').checked,magisk:$('b_magisk').checked});$('buildbtn').disabled=true;pollBuild()}catch(e){toast(e.message,'bad')}}
    async function pollBuild(){
      const jobs=await api('build');if(!jobs.length)return;const j=jobs[0];
      const el=$('buildlog');el.hidden=false;el.textContent=`[${j.desc}]\n`+j.log;el.scrollTop=1e9;
      if(!j.done)setTimeout(pollBuild,2000);else{$('buildbtn').disabled=false;toast(j.ok?'Image built. Select it when creating an instance':'Build failed, see log',j.ok?'ok':'bad');loadImages()}}

    async function installFiles(files){
      const t=$('target').value;if(!t)return toast('Start an instance first','bad');
      for(const f of files){
        const row=document.createElement('div');row.innerHTML=`<span>${esc(f.name)}</span><span class="muted">installing…</span>`;$('queue').prepend(row);
        try{const r=await fetch(`/api/emu/instances/${t}/install?filename=${encodeURIComponent(f.name)}`,{method:'POST',headers:{'Content-Type':'application/octet-stream'},body:f});
          const j=await r.json();if(!r.ok)throw new Error(j.error);row.lastChild.textContent='✓ '+(j.out||'done');row.lastChild.style.color='var(--ok)'}
        catch(e){row.lastChild.textContent='✗ '+e.message;row.lastChild.style.color='var(--bad)'}}
      loadApps()}
    function installPath(){const t=$('target').value;if(!t)return toast('Start an instance first','bad');
      toast('Installing…');api(`instances/${t}/install`,'POST',{path:$('i_path').value.trim()}).then(r=>{toast(r.out||'Installed','ok');loadApps()}).catch(e=>toast(e.message,'bad'))}

    // Drag & drop APKs straight onto an instance card (delegated: cards re-render on refresh).
    const APK_RE=/\.(apk|apkm|xapk|apks)$/i;
    async function dropInstall(name,files){
      const apks=files.filter(f=>APK_RE.test(f.name));
      if(!apks.length)return toast('Drop .apk / .apkm / .xapk / .apks files','bad');
      for(const f of apks){
        toast(`${name}: installing ${f.name}…`);
        try{const r=await fetch(`/api/emu/instances/${name}/install?filename=${encodeURIComponent(f.name)}`,{method:'POST',headers:{'Content-Type':'application/octet-stream'},body:f});
          const j=await r.json().catch(()=>({}));if(!r.ok)throw new Error(j.error||r.statusText);toast(`${name}: ${f.name} ✓ ${j.out||''}`.trim(),'ok')}
        catch(e){toast(`${name}: ${f.name} ✗ ${e.message}`,'bad')}}
      loadApps()}
    const instBox=$('insts');
    const cardOf=ev=>{const c=ev.target.closest&&ev.target.closest('.inst2[data-inst]');return c&&instBox.contains(c)?c:null};
    ['dragenter','dragover'].forEach(e=>instBox.addEventListener(e,ev=>{
      if(!(ev.dataTransfer&&[...ev.dataTransfer.types].includes('Files')))return;
      ev.preventDefault();const c=cardOf(ev);
      instBox.querySelectorAll('.inst2.dropping').forEach(x=>{if(x!==c)x.classList.remove('dropping')});
      if(c&&c.dataset.running==='1'){c.classList.add('dropping');ev.dataTransfer.dropEffect='copy'}else ev.dataTransfer.dropEffect='none'}));
    instBox.addEventListener('dragleave',ev=>{if(!instBox.contains(ev.relatedTarget))instBox.querySelectorAll('.inst2.dropping').forEach(x=>x.classList.remove('dropping'))});
    instBox.addEventListener('drop',ev=>{
      if(!(ev.dataTransfer&&ev.dataTransfer.files.length))return;
      ev.preventDefault();instBox.querySelectorAll('.inst2.dropping').forEach(x=>x.classList.remove('dropping'));
      const c=cardOf(ev);if(!c)return;
      if(c.dataset.running!=='1')return toast(`${c.dataset.inst} is not running — start it first`,'bad');
      dropInstall(c.dataset.inst,[...ev.dataTransfer.files])});
    const drop=$('drop');
    ['dragover','dragenter'].forEach(e=>drop.addEventListener(e,ev=>{ev.preventDefault();drop.classList.add('over')}));
    ['dragleave','drop'].forEach(e=>drop.addEventListener(e,ev=>{ev.preventDefault();drop.classList.remove('over')}));
    drop.addEventListener('drop',e=>installFiles([...e.dataTransfer.files]));
    $('file').onchange=e=>{installFiles([...e.target.files]);e.target.value=''};
    async function loadApps(){
      const t=$('target').value;if(!t){$('apps').innerHTML='<div class="muted">Select a running instance.</div>';return}
      try{const a=await api(`instances/${t}/apps`);
        $('apps').innerHTML=a.map(p=>`<div class="app"><span class="mono" style="font-size:12.5px">${esc(p)}</span><span class="row" style="margin:0"><button class="b sm" onclick="EmuDash.appAct('${esc(p)}','launch')">Open</button><button class="b sm" onclick="EmuDash.appAct('${esc(p)}','stop')">Stop</button><button class="b sm" onclick="EmuDash.appAct('${esc(p)}','clear')">Clear</button><button class="b sm dng" onclick="EmuDash.appAct('${esc(p)}','uninstall')">${ic('trash')}</button></span></div>`).join('')||'<div class="muted">No user apps installed.</div>'}
      catch(e){$('apps').innerHTML=`<div class="muted">${esc(e.message)}</div>`}}
    const appAct=(p,a)=>api(`instances/${$('target').value}/app`,'POST',{package:p,action:a}).then(()=>{toast(a+' ✓','ok');if(a==='uninstall')loadApps()}).catch(e=>toast(e.message,'bad'));

    let lib=[];
    const sz=n=>n>1e9?(n/1e9).toFixed(1)+' GB':(n/1e6).toFixed(0)+' MB';
    const ago=t=>{const m=(Date.now()-t)/6e4;return m<60?Math.round(m)+'m ago':m<1440?Math.round(m/60)+'h ago':Math.round(m/1440)+'d ago'};
    async function loadLib(){
      try{lib=await api('library')}catch(e){return}
      $('lib').innerHTML=lib.map((f,i)=>`<div class="lib"><div class="ico">${esc((f.app||f.name)[0].toUpperCase())}</div>
        <div class="nm"><b title="${esc(f.path)}">${esc(f.app?`${f.app} ${f.version||''}`:f.name)}</b><span class="muted">${esc(f.dir)} · ${sz(f.size)} · ${ago(f.mtime)}${f.arches?' · '+esc(f.arches.join(', ')):''}</span></div>
        ${f.compatible===true?'<span class="badge on">x86_64 ✓</span>':f.compatible===false?'<span class="badge w" title="ARM-only builds crash on this x86 image">ARM only</span>':''}
        <button class="b sm" onclick="EmuDash.installLib(${i})">Install</button></div>`).join('')||'<div class="muted">No APK / APKM files found.</div>';
      $('n_apps').innerHTML=lib.filter(f=>f.compatible!==false).slice(0,15).map((f,i)=>`<label class="chk"><input type="checkbox" value="${esc(f.path)}" ${/instagram/i.test(f.app||f.name)&&i===lib.filter(x=>x.compatible!==false).findIndex(x=>/instagram/i.test(x.app||x.name))?'checked':''}>${esc(f.app?`${f.app} ${f.version||''}`:f.name)} <span class="muted">${esc(f.dir)}</span></label>`).join('')||'<div class="muted">No compatible app files found.</div>';
      const n=insts.filter(i=>i.running&&i.adb).length;$('allbtn').hidden=n<2;$('allbtn').textContent=`Install to all ${n} running`}
    async function installLib(i,all){
      const f=lib[i];const targets=all?insts.filter(x=>x.running&&x.adb).map(x=>x.name):[$('target').value];
      if(!targets[0])return toast('Start an instance first','bad');
      if(f.compatible===false){
        const ok=await confirmModal({
          title:'ARM-only APK build',
          msg:`${f.app||f.name} is compiled for ARM and will likely crash on this x86_64 emulator unless ARM translation is enabled.`,
          pills:[{text:'Compatibility warning',cls:'bad'},{text:`Target: ${targets.join(', ')}`}],
          okText:'Install anyway',tone:'warn'});
        if(!ok)return;
      }
      for(const t of targets){toast(`Installing ${f.app||f.name} on ${t}…`);
        try{const r=await api(`instances/${t}/install`,'POST',{path:f.path});toast(`${t}: ${r.out||'installed'}`,'ok')}catch(e){toast(`${t}: ${e.message}`,'bad')}}
      loadApps()}
    function quickIG(){const i=lib.findIndex(f=>/instagram/i.test(f.app||f.name)&&f.compatible!==false);
      if(i<0)return toast('No compatible Instagram file found. Download the x86_64 .apkm from APKMirror into ~/Downloads','bad');installLib(i)}
    const installAllRunning=()=>{const i=lib.findIndex(f=>/instagram/i.test(f.app||f.name)&&f.compatible!==false);if(i<0)return toast('Pick a file with its Install button','bad');installLib(i,true)};
    let spName=null;
    function closeSpoof(){$('spoofModal').classList.remove('on')}
    function luhnCompleteJS(body){
      let sum=0,full=body.length+1;
      for(let i=0;i<body.length;i++){let d=+body[i];if((full-i)%2===0){d*=2;if(d>9)d-=9;}sum+=d;}
      return String((10-(sum%10))%10);
    }
    const randDigitsJS=n=>Array.from({length:n},()=>Math.floor(Math.random()*10)).join('');
    const randHexJS=n=>Array.from({length:n},()=>'0123456789abcdef'[Math.floor(Math.random()*16)]).join('');
    function serialForBrandJS(brand){
      const b=String(brand||'').toLowerCase();
      if(b==='samsung')return 'R5C'+randDigitsJS(9);
      if(['xiaomi','redmi','poco','oneplus'].includes(b))return randHexJS(8);
      const alpha='0123456789ABCDEFGHJKLMNPQRSTUVWXYZ';
      return Array.from({length:14},()=>alpha[Math.floor(Math.random()*alpha.length)]).join('');
    }
    function syncSpoofDropdowns(p){
      const sim=(p&&p.sim)||{},bld=(p&&p.build)||{};
      const cSel=document.getElementById('emu-sp_country');
      if(cSel&&sim.iso){const iso=String(sim.iso).toLowerCase();if([...cSel.options].some(o=>o.value===iso))cSel.value=iso;}
      const pSel=$('sp_preset');
      if(pSel){
        const hit=(spoofPresets.presets||[]).find(x=>x.mcc===sim.mcc&&x.mnc===sim.mnc)||(spoofPresets.presets||[]).find(x=>x.iso===String(sim.iso||'').toLowerCase());
        if(hit)pSel.value=hit.id;
      }
      const dSel=$('sp_device');
      if(dSel){
        const hit=(spoofPresets.devices||[]).find(x=>(bld.fingerprint&&x.fingerprint===bld.fingerprint)||x.model===bld.model);
        if(hit)dSel.value=hit.id;
      }
    }
    function updateImsiPreview(){
      $('sp_imsi').value=$('sp_mcc').value.trim()+$('sp_mnc').value.trim()+$('sp_msin').value.trim();
    }
    function applyCountryToModal(isoOrCountry,presetOverride){
      const countries=spoofPresets.countries||[];
      const iso=String((presetOverride&&presetOverride.iso)||isoOrCountry||'').toLowerCase();
      const c=countries.find(x=>x.iso===iso)||countries[0];
      const p=presetOverride||(c&&c.carriers&&c.carriers[0])||(spoofPresets.presets||[]).find(x=>x.iso===iso);
      if(!p)return;
      const prevIso=$('sp_iso').value.trim().toLowerCase();
      const prevMnc=$('sp_mnc').value.trim();
      const msinLen=Math.max(8,Math.min(10,15-String(p.mcc).length-String(p.mnc).length));
      let msin=$('sp_msin').value.trim().replace(/\D/g,'');
      if(prevIso!==p.iso||prevMnc!==String(p.mnc)||msin.length!==msinLen)msin=randDigitsJS(msinLen);
      const iin=String((p.iin||(c&&c.iccidPrefix)||'89')).replace(/\D/g,'').slice(0,10)||'89';
      let iccid=$('sp_iccid').value.trim();
      if(prevIso!==p.iso||prevMnc!==String(p.mnc)||!iccid.startsWith(iin)){
        const body=iin+randDigitsJS(Math.max(1,18-iin.length));
        iccid=body+luhnCompleteJS(body);
      }
      let phone=$('sp_phone').value.trim();
      const dial=(c&&c.dialCode)||(p.dialCode)||'+1';
      if(prevIso!==p.iso||!phone.startsWith(dial)){
        const pfxs=(c&&c.phonePrefixes)||[];
        const pfx=pfxs.length?pfxs[Math.floor(Math.random()*pfxs.length)]:'';
        const plen=(c&&c.phoneLen)||10;
        phone=dial+pfx+randDigitsJS(Math.max(4,plen-pfx.length));
      }
      $('sp_mcc').value=p.mcc;$('sp_mnc').value=p.mnc;$('sp_iso').value=p.iso;
      $('sp_op').value=p.operator;$('sp_net').value=p.network;
      $('sp_msin').value=msin;$('sp_imsi').value=p.mcc+p.mnc+msin;
      $('sp_iccid').value=iccid;$('sp_phone').value=phone;
      $('sp_tz').value=(c&&c.timezone)||p.timezone||$('sp_tz').value;
      $('sp_locale').value=(c&&c.locale)||p.locale||$('sp_locale').value;
      if(c&&c.smsExample&&$('sp_smsfrom'))$('sp_smsfrom').placeholder=c.smsExample;
      const cSel=document.getElementById('emu-sp_country');if(cSel&&p.iso)cSel.value=p.iso;
      const pSel=$('sp_preset');if(pSel&&p.id)pSel.value=p.id;
    }
    function fillSpoof(p){
      $('sp_mcc').value=p.sim.mcc||'';$('sp_mnc').value=p.sim.mnc||'';$('sp_iso').value=p.sim.iso||'';
      $('sp_op').value=p.sim.operator||'';$('sp_net').value=p.sim.network||'';
      $('sp_msin').value=p.sim.msin||'';$('sp_imsi').value=p.sim.imsi||'';
      $('sp_iccid').value=p.sim.iccid||'';$('sp_phone').value=p.sim.phone||'';
      $('sp_imei').value=p.ids.imei||'';$('sp_imei2').value=p.ids.imei2||'';
      $('sp_aid').value=p.ids.androidId||'';$('sp_serial').value=p.ids.serialno||'';
      $('sp_model').value=p.build.model||'';$('sp_fp').value=p.build.fingerprint||'';
      $('sp_tz').value=p.locale.timezone||'';$('sp_locale').value=p.locale.locale||'';
      $('sp_host').value=p.net.hostname||'';$('sp_bt').value=p.net.btName||'';$('sp_dev').value=p.net.deviceName||'';
      const c=(spoofPresets.countries||[]).find(x=>x.iso===String(p.sim.iso||'').toLowerCase());
      if(c&&c.smsExample&&$('sp_smsfrom'))$('sp_smsfrom').placeholder=c.smsExample;
      syncSpoofDropdowns(p);
    }
    function readSpoof(){
      return {sim:{mcc:$('sp_mcc').value.trim(),mnc:$('sp_mnc').value.trim(),iso:$('sp_iso').value.trim().toLowerCase(),operator:$('sp_op').value.trim(),network:$('sp_net').value.trim(),msin:$('sp_msin').value.trim(),iccid:$('sp_iccid').value.trim(),phone:$('sp_phone').value.trim()},
        ids:{imei:$('sp_imei').value.trim(),imei2:$('sp_imei2').value.trim(),androidId:$('sp_aid').value.trim(),serialno:$('sp_serial').value.trim()},
        build:{model:$('sp_model').value.trim(),fingerprint:$('sp_fp').value.trim()},
        locale:{timezone:$('sp_tz').value.trim(),locale:$('sp_locale').value.trim()},net:{hostname:$('sp_host').value.trim(),btName:$('sp_bt').value.trim(),deviceName:$('sp_dev').value.trim()}};
    }
    async function openSpoof(name){
      spName=name;$('sp_title').textContent='SIM / Device · '+name;
      if(!(spoofPresets&&spoofPresets.countries&&spoofPresets.countries.length)){
        try{Object.assign(spoofPresets,await api('spoof/presets'))}catch{}
      }
      const cSel=document.getElementById('emu-sp_country');
      if(cSel)cSel.innerHTML=(spoofPresets.countries||[]).map(c=>`<option value="${esc(c.iso)}">${esc(c.iso.toUpperCase())} · ${esc(c.name)}</option>`).join('');
      $('sp_preset').innerHTML=(spoofPresets.presets||[]).map(p=>`<option value="${esc(p.id)}">${esc(p.label)}</option>`).join('');
      $('sp_device').innerHTML=(spoofPresets.devices||[]).map(d=>`<option value="${esc(d.id)}">${esc(d.label)}</option>`).join('');
      $('spoofModal').classList.add('on');$('sp_log').hidden=true;
      try{const r=await api(`instances/${name}/spoof`);fillSpoof(r.profile);
        const sc=(typeof r.score==='number')?r.score:'?';
        const col=sc>=90?'#4ade80':sc>=70?'#fbbf24':'#f87171';
        const mm=(r.mismatches||[]);
        let html='<b style="color:'+col+'">Identity score: '+sc+'/100</b>';
        if(mm.length)html+=' · <span style="color:#f87171">'+mm.length+' mismatch(es)</span><br><span class="mono" style="font-size:11px;opacity:.8">'+esc(mm.slice(0,4).join(' · '))+'</span>';
        if(r.bootPending&&r.bootPending.length)html+='<br>BOOT pending: <span class="mono" style="font-size:11px">'+esc(r.bootPending.join(' · ').slice(0,200))+'</span> — needs <b>Recreate</b>.';
        $('sp_note').innerHTML=html;
      }catch(e){toast(e.message,'bad')}
    }
    if(document.getElementById('emu-sp_country'))document.getElementById('emu-sp_country').onchange=e=>applyCountryToModal(e.target.value);
    $('sp_preset').onchange=()=>{const p=(spoofPresets.presets||[]).find(x=>x.id===$('sp_preset').value);if(p)applyCountryToModal(p.iso,p)};
    $('sp_device').onchange=()=>{const d=(spoofPresets.devices||[]).find(x=>x.id===$('sp_device').value);if(!d)return;
      const oldBrand=($('sp_fp').value.split('/')[0]||'').toLowerCase();
      const newBrand=(d.brand||d.fingerprint.split('/')[0]||'').toLowerCase();
      $('sp_model').value=d.model;$('sp_fp').value=d.fingerprint;
      $('sp_bt').value=d.model;$('sp_dev').value=d.model;
      if(oldBrand!==newBrand||!$('sp_serial').value.trim())$('sp_serial').value=serialForBrandJS(newBrand)};
    ['sp_mcc','sp_mnc','sp_msin'].forEach(k=>{if($(k))$(k).oninput=updateImsiPreview});
    async function applySpoof(){
      const b=$('sp_apply');b.disabled=true;
      try{const r=await api(`instances/${spName}/spoof`,'POST',{profile:readSpoof()});
        $('sp_log').hidden=false;$('sp_log').textContent=(r.log||[]).join('\n')+'\n'+(r.note||'');
        toast('LIVE props applied','ok');await refresh()}catch(e){toast(e.message,'bad')}finally{b.disabled=false}}
    async function randomizeSpoof(){
      try{const r=await api(`instances/${spName}/spoof-randomize`,'POST',{});fillSpoof(r.profile);
        $('sp_log').hidden=false;$('sp_log').textContent=(r.log||[]).join('\n');
        toast('IDs randomized','ok')}catch(e){toast(e.message,'bad')}}
    async function recreateSpoof(){
      const bakeOn=!!(document.getElementById('emu-sp_bake')||{}).checked;
      const ok=await confirmModal({
        title:`Recreate ${spName}?`,
        msg:`Rebuilds container ${spName} with the updated BOOT props (IMEI, serial, build fingerprint, model).`,
        pills:[{text:'/data preserved',cls:'ok'},bakeOn?'Bakes identity image (~1 min)':'Fast recreate (~15s)'],
        okText:'Recreate',tone:'warn'});
      if(!ok)return;
      try{toast(bakeOn?'Baking identity image (≈1 min) then recreating…':'Recreating…');
        const r=await api(`instances/${spName}/spoof-recreate`,'POST',{profile:readSpoof(),bake:bakeOn});
        toast(r.note||'Recreated','ok');closeSpoof();await refresh()}catch(e){toast(e.message,'bad')}}
    async function verifySpoof(){
      // Live audit, not the stored profile: what an SDK on the device would see.
      try{
        const r=await api(`instances/${spName}/identity`);
        if(r.error){toast(r.error,'bad');return}
        const k=r.key||{};
        const line=(t,v)=>String(t).padEnd(16)+v;
        const out=[line('SCORE',r.score+' / 100'),
          line('model',`${k.brand} ${k.model} (${k.device})`),
          line('fingerprint',k.fingerprint),
          line('description',k.description),
          line('flavor/user',`${k.flavor} / ${k.buildUser}@${k.buildHost}`),
          line('build date',`${k.date}  (utc ${k.dateUtc})`),
          line('security patch',k.patch),
          line('tags',k.tags),
          line('serial',`${k.serial}  boot=${k.bootSerial||'<empty>'}`),
          line('hardware',`${k.hardware}  abi ${k.abi}`)];
        if(r.tells&&r.tells.length) out.push('','STOCK TELLS (fatal):',...r.tells.map(t=>'  '+t));
        else out.push('','stock tells: none');
        if(r.faults&&r.faults.length) out.push('','INCONSISTENCIES:',...r.faults.map(t=>'  '+t));
        else out.push('inconsistencies: none');
        if(r.mismatches&&r.mismatches.length) out.push('','PROFILE MISMATCHES:',...r.mismatches.map(m=>`  ${m.key}: want ${m.want} got ${m.got}`));
        if(r.residuals&&r.residuals.length) out.push('',`known platform residuals (${r.residuals.length}, unfixable here):`,...r.residuals.map(t=>'  '+t));
        $('sp_log').hidden=false;$('sp_log').textContent=out.join('\n');
        toast(`Identity ${r.score}/100`+((r.tells&&r.tells.length)?' — STOCK TELLS':''), (r.tells&&r.tells.length)?'bad':'ok');
      }catch(e){toast(e.message,'bad')}}
    async function sendSMS(){
      try{const r=await api(`instances/${spName}/sms`,'POST',{from:$('sp_smsfrom').value,text:$('sp_smstext').value});
        toast('SMS injected','ok')}catch(e){toast(e.message,'bad')}}
    async function simCall(){
      try{await api(`instances/${spName}/call`,'POST',{from:$('sp_smsfrom').value||'+15551234567'});
        toast('Call simulated (RINGING→IDLE)','ok')}catch(e){toast(e.message,'bad')}}
    let lbName=null;
    function closeLab(){$('labModal').classList.remove('on')}
    function openLab(name){lbName=name;$('lb_title').textContent='Device Lab · '+name;$('labModal').classList.add('on');$('lb_caps').hidden=true;$('lb_log').hidden=true;loadCaps();if(!$('lb_mem').value)resDefaults().catch(()=>{})}
    async function loadCaps(){try{const c=await api(`instances/${lbName}/caps`);$('lb_caps').hidden=false;$('lb_caps').textContent=JSON.stringify(c,null,1).slice(0,3000)}catch(e){toast(e.message,'bad')}}
    async function setBat(ch){const v=$('lb_bat').value;try{await api(`instances/${lbName}/battery`,'POST',v===''?{charging:!!ch}:{level:+v,charging:!!ch});toast('Battery set','ok')}catch(e){toast(e.message,'bad')}}
    async function resetBat(){try{await api(`instances/${lbName}/battery`,'POST',{reset:true});toast('Battery reset','ok')}catch(e){toast(e.message,'bad')}}
    const _net={};
    async function netT(k){try{const cur=k==='airplane'?{airplane:!(_net.airplane==='1')}:k==='wifi'?{wifi:!(_net.wifi==='1')}:{mobileData:!(_net.data==='1')};
      const r=await api(`instances/${lbName}/network`,'POST',cur);Object.assign(_net,await api(`instances/${lbName}/network`));toast('Network: '+(r.log||[]).join(','),'ok')}catch(e){toast(e.message,'bad')}}
    async function setLoc(){try{const r=await api(`instances/${lbName}/location`,'POST',{lat:+$('lb_lat').value,lon:+$('lb_lon').value});
      $('lb_locnote').textContent=(r.applied||[]).join(' · ')+' — '+(r.note||'');toast('Location set','ok')}catch(e){toast(e.message,'bad')}}
    async function startRoute(){try{const pts=$('lb_route').value.split(';').map(s=>s.split(',')).filter(a=>a.length===2).map(a=>({lat:+a[0],lon:+a[1]}));
      await api(`instances/${lbName}/route`,'POST',{points:pts,intervalMs:3000});toast(`Route playing (${pts.length} pts)`,'ok')}catch(e){toast(e.message,'bad')}}
    async function stopRoute(){try{await api(`instances/${lbName}/route?stop=1`,'POST',{});toast('Route stopped','ok')}catch(e){toast(e.message,'bad')}}
    async function setDisp(){try{const r=await api(`instances/${lbName}/display`,'POST',{width:$('lb_w').value,height:$('lb_h').value,dpi:$('lb_dpi').value});
      toast((r.log||[]).join(', ')||'Display set','ok')}catch(e){toast(e.message,'bad')}}
    async function resetDisp(){try{await api(`instances/${lbName}/display`,'POST',{reset:true});toast('Display reset','ok')}catch(e){toast(e.message,'bad')}}
    async function devT(k){try{const cur=await api(`instances/${lbName}/devtools`);const on=k==='layoutBounds'||k==='overdraw'?!(cur[k]):!(cur[k]==='1');
      await api(`instances/${lbName}/devtools`,'POST',{[k]:on});toast(k+' → '+(on?'on':'off'),'ok')}catch(e){toast(e.message,'bad')}}
    async function setRoot(on){try{const r=await api(`instances/${lbName}/root`,'POST',{enable:!!on});toast('whoami: '+(r.whoami||'?'),'ok')}catch(e){toast(e.message,'bad')}}
    async function setRes(){try{const r=await api(`instances/${lbName}/resources`,'POST',{memory:$('lb_mem').value||undefined,cpus:$('lb_cpu').value||undefined});toast('Resources updated','ok')}catch(e){toast(e.message,'bad')}}
    // Fleet-wide RAM/CPU: one call, `docker update` per instance (works on stopped
    // containers too, so a whole fleet can be re-sized without booting anything).
    async function setResAll(){try{const r=await api('resources','POST',{memory:$('lb_mem').value||undefined,cpus:$('lb_cpu').value||undefined});
      const bad=(r.results||[]).filter(x=>!x.ok);
      toast(`Resources → ${r.applied}/${r.total} ${r.note||''}${bad.length?` · failed: ${bad.map(b=>b.name).join(',')}`:''}`,bad.length?'bad':'ok')}catch(e){toast(e.message,'bad')}}
    async function resDefaults(){try{const r=await api('resources');
      if($('lb_mem'))$('lb_mem').value=r.defaults.memMb;if($('lb_cpu'))$('lb_cpu').value=r.defaults.cpus;
      const n=$('lb_res');if(n)n.textContent=`host ${r.host.memMb} MB / ${r.host.cpus} threads${r.host.dri?' · GPU /dev/dri':' · no /dev/dri (software GL)'} → recommended ${r.defaults.memMb} MB / ${r.defaults.cpus} cpu`;
      toast('Recommended limits filled','ok')}catch(e){toast(e.message,'bad')}}
    async function huSeed(){try{const r=await api(`instances/${lbName}/humanize`,'POST',{contacts:+$('lb_huc').value,calls:+$('lb_hul').value,photos:+$('lb_hup').value});
      $('lb_log').hidden=false;$('lb_log').textContent=(r.log||[]).join('\n').slice(0,2000)+'\ncounts: '+JSON.stringify(r.counts||{});
      toast('Humanized','ok')}catch(e){toast(e.message,'bad')}}
    async function recStart(){try{await api(`instances/${lbName}/screenrecord?sub=start`,'POST',{limit:120});$('lb_rec').textContent='recording…';toast('Recording','ok')}catch(e){toast(e.message,'bad')}}
    async function recStop(){try{const r=await api(`instances/${lbName}/screenrecord?sub=stop`,'POST',{});$('lb_rec').textContent='';
      const a=document.createElement('a');a.href=`/api/emu/instances/${lbName}/screenrecord?sub=file&file=${encodeURIComponent(r.file)}`;a.download=r.file;a.click();toast('Saved '+r.file,'ok')}catch(e){toast(e.message,'bad')}}
    [[$('modal'),closeCreate],[$('spoofModal'),closeSpoof],[$('proxyModal'),closeProxy],[$('labModal'),closeLab]].forEach(([m,fn])=>{if(m)m.addEventListener('click',e=>{if(e.target===m)fn()})});
    ['px_host','px_port','px_user','px_pass'].forEach(k=>{const el=document.getElementById('emu-'+k);if(el)el.addEventListener('input',()=>pxSet('pool',''));});
    const closeMenus=except=>emuRoot.querySelectorAll('details.more[open]').forEach(d=>{if(d!==except)d.removeAttribute('open');});
    document.addEventListener('pointerdown',e=>{const hit=e.target.closest&&e.target.closest('details.more');closeMenus(hit);});
    emuRoot.addEventListener('toggle',e=>{const d=e.target;if(d&&d.matches&&d.matches('details.more')&&d.open)closeMenus(d);},true);
    emuRoot.addEventListener('click',e=>{const btn=e.target.closest&&e.target.closest('details.more .menu > button');if(btn)closeMenus();});
    document.addEventListener('keydown',e=>{if(e.key==='Escape'){closeMenus();closeCreate();closeSpoof();closeProxy();closeLab()}});
    {const q=$('q');if(q){let typed=false;q.addEventListener('keydown',()=>{typed=true});q.addEventListener('paste',()=>{typed=true});
      [0,300,1000,2500,5000].forEach(ms=>setTimeout(()=>{if(!typed&&q.value){q.value='';refresh()}},ms))}}
    let emuLoaded=false;
    function ensureBoot(){if(!emuVisible())return;if(!emuLoaded){emuLoaded=true;loadSys();loadImages();loadLib();loadSpoofMeta();}refresh();loadSys();}
    setTimeout(ensureBoot,120);
    setInterval(function(){if(emuVisible())refresh();},10000);window.addEventListener('hashchange',function(){setTimeout(ensureBoot,50)});setInterval(function(){if(emuVisible())loadSys();},30000);
    var EmuDash={reset:reset,bulk:bulk,proxyOff:proxyOff,pxSpec:pxSpec,pxSaved:pxSaved,pxTest:pxTest,pxApply:pxApply,pxPickPool:pxPickPool,pxPickCountry:pxPickCountry,pxParsePaste:pxParsePaste,openProxy:openProxy,closeProxy:closeProxy,stopAll:stopAll,appAct:appAct,openLab:openLab,openSpoof:openSpoof,installLib:installLib,act:act,key:key,del:del,logs:logs,harden:harden,trustCheck:trustCheck,recreateLan:recreateLan,api:api,applySpoof:applySpoof,build:build,closeCreate:closeCreate,closeLab:closeLab,closeSpoof:closeSpoof,createInst:createInst,devT:devT,huSeed:huSeed,installAllRunning:installAllRunning,installPath:installPath,loadApps:loadApps,loadCaps:loadCaps,loadLib:loadLib,netT:netT,openCreate:openCreate,quickIG:quickIG,randomizeSpoof:randomizeSpoof,recStart:recStart,recStop:recStop,recreateSpoof:recreateSpoof,refresh:refresh,resetBat:resetBat,resetDisp:resetDisp,sendSMS:sendSMS,setBat:setBat,setDisp:setDisp,setLoc:setLoc,setRes:setRes,setResAll:setResAll,resDefaults:resDefaults,setRoot:setRoot,simCall:simCall,startRoute:startRoute,stopRoute:stopRoute,verifySpoof:verifySpoof};window.EmuDash=EmuDash;
  }
  function boot() {
    if (!document.getElementById('emu-root')) return;
    shell();
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();

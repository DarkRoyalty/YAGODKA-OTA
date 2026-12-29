import { useEffect, useState } from 'react';

type Channel = { id: string; track: 'stable' | 'beta'; variant: 'akane' | 'vk-stock'; status: 'empty' | 'published'; current_build: null };
const API = import.meta.env.VITE_API_URL ?? 'http://localhost:8000';
const labels: Record<string, string> = { 'stable-akane': 'Stable · Akane', 'stable-vk-stock': 'Stable · VK Stock', 'beta-akane': 'Beta · Akane', 'beta-vk-stock': 'Beta · VK Stock' };

export default function App() {
  const [channels, setChannels] = useState<Channel[]>([]);
  const [apiState, setApiState] = useState<'loading' | 'online' | 'offline'>('loading');
  const [active, setActive] = useState('Overview');
  useEffect(() => {
    fetch(`${API}/api/v1/channels`).then(r => { if (!r.ok) throw new Error('API unavailable'); return r.json(); })
      .then(data => { setChannels(data); setApiState('online'); }).catch(() => setApiState('offline'));
  }, []);
  return <div className="shell">
    <aside className="sidebar">
      <div className="brand"><div className="brand-mark">Y</div><div><b>YAGODKA</b><span>OTA CONTROL</span></div></div>
      <div className="side-label">WORKSPACE</div>
      {['Overview', 'GitHub', 'FTP / Storage', 'History'].map(item => <button key={item} className={`nav-item ${active === item ? 'selected' : ''}`} onClick={() => setActive(item)}><span className="nav-dot" />{item}</button>)}
      <div className="side-label channels-label">RELEASE CHANNELS</div>
      {channels.map(ch => <div className="channel-nav" key={ch.id}><i className={ch.track === 'stable' ? 'stable-dot' : 'beta-dot'} />{labels[ch.id]}</div>)}
      <div className="sidebar-bottom"><div className="avatar">DR</div><div><b>Release Admin</b><span>Workspace owner</span></div><span className="more">···</span></div>
    </aside>
    <main className="main">
      <header className="topbar"><div className="crumb">Workspace <span>/</span> {active}</div><div className="top-actions"><span className={`connection ${apiState}`}><i />{apiState === 'online' ? 'API connected' : apiState === 'offline' ? 'API unavailable' : 'Connecting'}</span><button className="icon-btn" aria-label="Notifications">♧</button><div className="avatar small">DR</div></div></header>
      <section className="content">
        <div className="eyebrow">RELEASE MANAGEMENT <span>•</span> CONTROL CENTER</div>
        <div className="heading-row"><div><h1>Release overview</h1><p>Manage Android builds, publication channels and delivery history.</p></div><button className="primary" disabled>＋ Import build <span className="soon">COMING NEXT</span></button></div>
        <div className="stats"><div className="stat-card"><span>ACTIVE CHANNELS</span><strong>{channels.length || '—'}<small> / 4</small></strong><em>Independent release tracks</em></div><div className="stat-card"><span>AVAILABLE BUILDS</span><strong>—</strong><em>Build registry not connected</em></div><div className="stat-card"><span>PUBLICATIONS</span><strong>—</strong><em>Audit service not connected</em></div><div className="stat-card"><span>DELIVERY STATUS</span><strong className="muted-value">Standby</strong><em>Waiting for first release</em></div></div>
        <div className="section-head"><div><h2>Release channels</h2><p>Each channel has its own current APK pointer.</p></div><span className="section-tag">{channels.length} CONFIGURED</span></div>
        <div className="channel-grid">{channels.map(ch => <article className="release-card" key={ch.id}><div className="release-top"><span className={`track-pill ${ch.track}`}>{ch.track}</span><span className="variant">{ch.variant === 'akane' ? 'AKANE' : 'VK STOCK'}</span></div><h3>{labels[ch.id]}</h3><div className="empty-state"><div className="empty-icon">↥</div><b>No build published</b><span>Import a build to prepare this channel.</span></div><div className="release-foot"><span><i className="status-dot" /> Channel empty</span><button disabled>Manage ↗</button></div></article>)}</div>
        <div className="bottom-grid"><section className="panel"><div className="panel-title"><div><h2>Recent builds</h2><p>Uploaded APK artifacts</p></div><button disabled>View all ↗</button></div><div className="blank-row"><div className="file-icon">APK</div><div><b>No builds yet</b><span>Imported artifacts will appear here.</span></div><span className="demo-chip">EMPTY</span></div></section><section className="panel"><div className="panel-title"><div><h2>Activity log</h2><p>Publication and admin events</p></div><button disabled>History ↗</button></div><div className="activity-empty">Your release activity will appear here.</div></section></div>
        <footer>YAGODKA OTA <span>·</span> EARLY ACCESS SCAFFOLD <span className="footer-right">SECURE RELEASE PIPELINE · NOT YET ACTIVE</span></footer>
      </section>
    </main>
  </div>;
}

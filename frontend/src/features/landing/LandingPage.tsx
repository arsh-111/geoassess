import { useRef, useState } from 'react';
import { Link } from 'react-router';
import '@fontsource-variable/archivo/wdth.css';
import { useAssets } from '../../api/hooks/assets';
import type { AssetSummary, AssetType } from '../../api/types';
import { signInNeeded } from '../../app/auth';
import { useConsent } from '../../app/consent';
import { filterAssets } from '../gallery/filterAssets';
import { SiteModel, type SiteKind } from './SiteModel';
import Topography from './Topography';
import { useScroll } from './useScroll';
import './landing.css';

const SITES: { kind: SiteKind; types: AssetType[]; name: string; open: string; text: string }[] = [
  {
    kind: 'dam',
    types: ['dam', 'tailings'],
    name: 'Dams and tailings',
    open: 'Open dams and tailings',
    text: 'Pore pressure, seepage, crest movement and joints, read against reservoir level and rain.',
  },
  {
    kind: 'mine',
    types: ['mine'],
    name: 'Open-pit mines',
    open: 'Open mines',
    text: 'Slope prisms, extensometers, pore pressure and blast vibration, read against excavation and rain.',
  },
  {
    kind: 'lake',
    types: ['lake'],
    name: 'Lake embankments',
    open: 'Open lake sites',
    text: 'Embankment pressure, seepage, slope movement and settlement, read against lake level and rain.',
  },
  {
    kind: 'metro_station',
    types: ['metro_station'],
    name: 'Metro stations',
    open: 'Open metro stations',
    text: 'Wall deflection, strut strain, tunnel convergence and street settlement, read against excavation and groundwater.',
  },
  {
    kind: 'airport',
    types: ['airport'],
    name: 'Airports',
    open: 'Open airports',
    text: 'Runway settlement, subgrade pressure, joints and pavement strain, read against traffic and rain.',
  },
];

const TASKS = [
  {
    question: 'Is it behaving as usual?',
    text: 'Monitor shows the asset in 3D with the instruments that need attention, and leaves the rest quiet.',
    link: 'Open Monitor',
    to: (id: string) => `/assets/${id}?mode=monitor`,
  },
  {
    question: 'What changed, where and since when?',
    text: 'Investigate sets each reading against what was expected and ranks the likely causes, a faulty instrument included.',
    link: 'Open Investigate',
    to: (id: string) => `/assets/${id}?mode=investigate`,
  },
  {
    question: 'How did it build up?',
    text: 'Replay steps the whole asset through time and jumps from event to event.',
    link: 'Open Replay',
    to: (id: string) => `/assets/${id}?mode=replay`,
  },
  {
    question: 'What should we check on site?',
    text: 'Field mode records readings, photos and inspections on a phone, and sends them once there is a signal.',
    link: 'Open Field mode',
    to: (id: string) => `/field/${id}`,
  },
  {
    question: 'What do we report?',
    text: 'Reports builds status and evidence PDFs, on demand or on a schedule.',
    link: 'Open Reports',
    to: (id: string) => `/assets/${id}?view=reports`,
  },
];

const alerts = (assets: AssetSummary[]) =>
  assets.reduce((n, a) => n + (a.status_counts.ALERT ?? 0), 0);

function Hero({ assets }: { assets: AssetSummary[] }) {
  const ref = useRef<HTMLElement>(null);
  // 0 at the top; 1 once the hero has scrolled away and the landscape has tipped up into a map.
  const [away, setAway] = useState(0);
  const [paused, setPaused] = useState(false);
  useScroll(() => {
    const box = ref.current?.getBoundingClientRect();
    const top = ref.current?.closest('main')?.getBoundingClientRect().top ?? 0; // the scroller
    if (box?.height)
      setAway(Math.round(Math.min(1, Math.max(0, (top - box.top) / box.height)) * 100) / 100);
  });
  const instruments = assets.reduce((n, a) => n + a.sensor_count, 0);

  return (
    <section ref={ref} className="hero" aria-labelledby="hero-title">
      <Topography
        className="hero-ground"
        lightMode
        color="#2456c8"
        lineCount={22}
        lineWidth={1.2}
        elevation={1 - 0.6 * away}
        tilt={32 + 58 * away}
        speed={paused ? 0 : 0.15}
        morph={paused ? 0 : 0.12}
        glow={0}
        foreground={0.2}
        fog={0.35}
        detail={0.35}
        dpr={Math.min(window.devicePixelRatio || 1, 1.5)}
      />
      <div className="hero-text">
        <h1 id="hero-title">See what the ground is doing, and why.</h1>
        <p>
          SensorSense compares every instrument on a site with what the rain, the water level and
          the works say it should read. When one departs, you see where, since when, and the likely
          cause.
        </p>
        <Link to="/assets" className="btn btn-primary">
          Open assets
        </Link>
        <a href="#sites" className="btn">
          See the sites it covers
        </a>
        {assets.length > 0 && (
          <p className="hero-live">
            On alert now: {alerts(assets)} of {instruments} instruments, across {assets.length}{' '}
            {assets.length === 1 ? 'asset' : 'assets'}.
          </p>
        )}
      </div>
      <button
        type="button"
        className="btn hero-pause"
        aria-pressed={paused}
        onClick={() => setPaused(!paused)}
      >
        Pause motion
      </button>
    </section>
  );
}

function Sites({ assets }: { assets: AssetSummary[] | undefined }) {
  const [site, setSite] = useState(SITES[0]!);
  const mine = assets?.filter((a) => site.types.includes(a.type));
  return (
    <section id="sites" className="sites" aria-labelledby="sites-title">
      <div className="sites-text">
        <h2 id="sites-title">Built around five kinds of ground</h2>
        <div className="sites-list" role="group" aria-label="Kind of site">
          {SITES.map((s) => (
            <button key={s.kind} type="button" aria-pressed={s === site} onClick={() => setSite(s)}>
              {s.name}
            </button>
          ))}
        </div>
        <div className="sites-facts" aria-live="polite">
          <p>{site.text}</p>
          {mine && (
            <p>
              {mine.length === 0
                ? 'None added yet.'
                : `${mine.length} in this workspace, ${alerts(mine)} instruments on alert.`}
            </p>
          )}
          <Link to={`/assets?type=${site.types.join(',')}`} className="btn btn-primary">
            {site.open}
          </Link>
        </div>
      </div>
      <figure>
        <SiteModel
          kind={site.kind}
          label={`${site.name}: contour model of the demo site with its instruments`}
        />
        <figcaption>
          Contours and instrument positions come from the demo site’s own 3D model. Heights are
          exaggerated. Drag to turn it.
        </figcaption>
      </figure>
    </section>
  );
}

export function LandingPage() {
  // Public page: with sign-on enabled, ask the API only once the visitor is signed in.
  const assets = useAssets(!signInNeeded()).data?.items;
  const worst = assets && filterAssets(assets, { types: [], search: '' })[0];
  const reopenConsent = useConsent((s) => s.reopen);

  return (
    <div className="landing">
      <Hero assets={assets ?? []} />
      <Sites assets={assets} />
      <section className="tasks" aria-labelledby="tasks-title">
        <h2 id="tasks-title">Start from the question you have</h2>
        <ul>
          {TASKS.map((t) => (
            <li key={t.link}>
              <h3>{t.question}</h3>
              <p>{t.text}</p>
              <Link to={worst ? t.to(worst.id) : '/assets'}>{t.link}</Link>
            </li>
          ))}
        </ul>
        {worst && (
          <p className="tasks-note">
            These open {worst.name}. Pick another from <Link to="/assets">Assets</Link>.
          </p>
        )}
      </section>
      <section className="proof" aria-labelledby="proof-title">
        <h2 id="proof-title">What it has been tested on</h2>
        <div>
          <p>
            The demo assets are synthetic: two years of hourly readings with known faults planted in
            them. On two runs kept back from tuning, SensorSense named the right cause in 121 of 134
            cases and found 15 of 18 structural incidents within 90 days, typically after about
            three weeks.
          </p>
          <p>
            It supports an engineer’s judgement. It is not a certified safety system, and it does
            not replace inspection.
          </p>
        </div>
      </section>
      <footer className="landing-foot">
        <Link to="/assets">All assets</Link>
        <a href="/docs">API reference</a>
        <button type="button" onClick={reopenConsent}>
          Cookie settings
        </button>
      </footer>
    </div>
  );
}

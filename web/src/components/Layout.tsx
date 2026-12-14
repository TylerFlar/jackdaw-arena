import type { ReactNode } from "react";
import { Link, NavLink, useLocation } from "react-router";
import { ARCHIVE, ARCHIVE_DOWNLOADS } from "../api/archive";
import { useMe, useProviders, useSignOut } from "../api/hooks";
import { useArt } from "../art/art";

/** Every page of the archived site says so first. */
function ClosedNotice() {
  return (
    <div className="notice" role="note">
      <strong>Jackdaw Arena has closed.</strong> This is an archive of its leaderboards, agents and runs as they
      stood on December 13, 2026, and it no longer plays. Hosting the games cost more than a hobby project can
      carry. Each agent's best run on each track can still be watched here, and every run's tape is in the{" "}
      <a href={ARCHIVE_DOWNLOADS}>downloads</a>, to replay and verify with jackdaw. Thanks to everyone who played.
    </div>
  );
}

export function signInHref(provider: string, next: string): string {
  return `/auth/login/${encodeURIComponent(provider)}?next=${encodeURIComponent(next)}`;
}

function SignIn() {
  const { data: providers } = useProviders();
  const location = useLocation();
  const next = location.pathname + location.search;
  if (!providers?.length) return null;
  if (providers.length === 1) {
    const p = providers[0]!;
    // A full-page navigation: the sign-in round trip goes through the provider.
    return (
      <a className="button primary" href={signInHref(p.id, next)}>
        Sign in with {p.name}
      </a>
    );
  }
  return (
    <Link className="button primary" to={`/signin?next=${encodeURIComponent(next)}`}>
      Sign in
    </Link>
  );
}

export function Layout({ children }: { children: ReactNode }) {
  const { data: me } = useMe();
  const signOut = useSignOut();
  const art = useArt();
  return (
    <div className="shell">
      <header className="header">
        <div className="container">
          <Link className="brand" to="/">
            <span aria-hidden="true">♠</span> Jackdaw Arena
          </Link>
          <nav className="nav" aria-label="Main">
            <NavLink to="/" end>
              Leaderboard
            </NavLink>
            <NavLink to="/docs">{ARCHIVE ? "How it worked" : "Get started"}</NavLink>
            {me && <NavLink to="/me">Your agents</NavLink>}
          </nav>
          <div className="user">
            {me ? (
              <>
                {me.user.avatar_url && <img className="avatar" src={me.user.avatar_url} alt="" />}
                <span className="small">{me.user.login}</span>
                <button type="button" onClick={() => signOut.mutate()}>
                  Sign out
                </button>
              </>
            ) : (
              <SignIn />
            )}
          </div>
        </div>
      </header>
      <main>
        <div className="container">
          {ARCHIVE && <ClosedNotice />}
          {children}
        </div>
      </main>
      <footer className="footer">
        <div className="container">
          <span>
            Runs on <a href="https://github.com/TylerFlar/jackdaw-balatro">jackdaw</a>
          </span>
          <a href="https://github.com/TylerFlar/jackdaw-arena">Source</a>
          {ARCHIVE ? <a href={ARCHIVE_DOWNLOADS}>Downloads</a> : <a href="/api/docs">API</a>}
          <span>
            Not affiliated with LocalThunk or Playstack.{art && ` ${art.credit}`}
          </span>
        </div>
      </footer>
    </div>
  );
}

import { useCallback, useEffect, useState } from 'react';
import { AppShell } from '@lodge/layout';
import { getEntities, refreshData } from '@lodge/sdk';
import { LayoutDashboard, RefreshCw } from 'lucide-react';
import { RecordDialog } from './components/RecordDialog';
import { RecordList } from './components/RecordList';
import {
  Button,
  LoadError,
  Loading,
  SearchBox,
  Tiles,
  toneAt,
  typeIcon,
  useLoad,
} from './components/ui';
import { loadTypes, type LinkedRecord, type RecordType } from './lib/everyType';
import type { Row } from './lib/records';

const TITLE = 'App';
const OVERVIEW = 'overview';

/** The overview shows the two types with the most to say. */
const fullest = (types: RecordType[]): RecordType[] =>
  [...types].sort((a, b) => b.properties.length - a.properties.length).slice(0, 2);

export default function App() {
  const [version, setVersion] = useState(0);
  const [section, setSection] = useState(OVERVIEW);
  const [query, setQuery] = useState('');
  const [opened, setOpened] = useState<{ row: Row; type: RecordType } | null>(null);
  const [problem, setProblem] = useState('');
  const loaded = useLoad(`types:${version}`, loadTypes);
  // Kept through a reload, so the screen does not empty while it re-reads.
  const [types, setTypes] = useState<RecordType[] | null>(null);
  useEffect(() => { if (loaded.data) setTypes(loaded.data); }, [loaded.data]);

  const reload = useCallback(() => {
    void refreshData().finally(() => setVersion((n) => n + 1));
  }, []);

  // A new project's records arrive while the app is open: look again until they do.
  const waiting = types?.length === 0;
  useEffect(() => {
    if (!waiting || version > 100) return undefined;
    const timer = window.setTimeout(reload, 5000);
    return () => window.clearTimeout(timer);
  }, [waiting, version, reload]);

  const closeRecord = useCallback(() => setOpened(null), []);
  const openLinked = async (linked: LinkedRecord) => {
    const type = types?.find((item) => item.name === linked.type);
    if (!type) return;
    try {
      const [row] = await getEntities([linked.id], {
        fields: type.properties.map((property) => property.name),
        includeAll: true,
      });
      if (!row) throw new Error('It may have been removed.');
      setProblem('');
      setOpened({ row: row as Row, type });
    } catch (reason) {
      setProblem(`Could not open ${linked.name}. ${reason instanceof Error ? reason.message : reason}`);
    }
  };

  const all = types ?? [];
  const tone = (type: RecordType) => type.color ?? toneAt(all.indexOf(type));
  const current = all.find((type) => type.name === section);
  const go = (id: string) => { setSection(id); setQuery(''); };

  return (
    <AppShell
      title={TITLE}
      sections={[
        { id: OVERVIEW, label: 'Overview', icon: LayoutDashboard },
        ...all.map((type) => ({
          id: type.name,
          label: type.display_name,
          icon: typeIcon(type.icon),
          count: type.count,
        })),
      ]}
      value={current ? section : OVERVIEW}
      onChange={go}
      toolbar={
        <>
          {current && (
            <SearchBox value={query} onChange={setQuery} label={`Search ${current.display_name.toLowerCase()}`} />
          )}
          <Button onClick={reload}><RefreshCw size={14} aria-hidden /> Reload</Button>
        </>
      }
    >
      {loaded.error && <LoadError what="records" error={loaded.error} onRetry={reload} />}
      {problem && <p role="alert" className="mb-3 text-sm text-destructive">{problem}</p>}
      {!types && !loaded.error && <Loading what="records" />}
      {waiting && <p className="py-10 text-center text-sm text-muted-foreground">No records yet</p>}
      {current && (
        <RecordList
          key={current.name}
          type={current}
          types={all}
          query={query}
          version={version}
          onOpen={(row) => setOpened({ row, type: current })}
        />
      )}
      {!current && all.length > 0 && (
        <div className="space-y-6">
          <Tiles
            tiles={all.slice(0, 4).map((type) => ({
              id: type.name,
              label: type.display_name,
              value: type.count.toLocaleString(),
              icon: typeIcon(type.icon),
              tone: tone(type),
              onClick: () => go(type.name),
            }))}
          />
          {fullest(all).map((type) => (
            <section key={type.name}>
              <h2 className="mb-2 text-sm font-semibold">{type.display_name}</h2>
              <RecordList
                type={type}
                types={all}
                first={5}
                version={version}
                onOpen={(row) => setOpened({ row, type })}
              />
            </section>
          ))}
        </div>
      )}
      {opened && (
        <RecordDialog
          key={opened.row.id}
          row={opened.row}
          type={opened.type}
          types={all}
          onOpenLinked={(linked) => void openLinked(linked)}
          onClose={closeRecord}
        />
      )}
    </AppShell>
  );
}

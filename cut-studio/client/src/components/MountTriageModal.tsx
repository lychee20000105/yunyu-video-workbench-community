import { preferences } from '../store/preferences';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { AnimatePresence, motion } from 'motion/react';
import {
  ArrowLeft,
  ArrowRight,
  Camera,
  CaretRight,
  Check,
  CheckCircle,
  Eye,
  FilmStrip,
  Folder,
  HardDrives,
  Image as ImageIcon,
  MagnifyingGlass,
  Play,
  Plus,
  ShieldCheck,
  Sparkle,
  Tag,
  Trash,
  WarningCircle,
  X,
} from '@phosphor-icons/react';
import { api, apiUrl, triageStreamUrl, triageThumbUrl } from '../api';
import { QuickLookModal } from './QuickLookModal';
import type {
  TaxonomyDomain,
  TriageAction,
  TriageBlockedItem,
  TriageEntry,
  TriageRuleInput,
  TriageSample,
  TriageSession,
  TriageUnmatchedPolicy,
  TriageVolume,
} from '../types';

export interface MountTriageCommitDone {
  sessionId: string;
  rootId: string;
  jobId: string | null;
  volume: TriageVolume;
  trashMovedCount: number;
  trashBlocked: TriageBlockedItem[];
}

interface MountTriageModalProps {
  open: boolean;
  targetPath?: string | null;
  targetRootId?: string | null;
  taxonomy: TaxonomyDomain[];
  onRefreshBootstrap: () => Promise<void>;
  onCommitted: (result: MountTriageCommitDone) => void;
  onToast: (msg: string) => void;
  onBatch?: (root:string,dir:string)=>void;
  onClose: () => void;
}

type FilterTab = 'all' | 'pending' | 'portrait' | 'included' | 'excluded';

interface StoredTriageDraft {
  identity?: string;
  updatedAt: number;
  defaultDomain: string | null;
  defaultTags: string[];
  unmatchedPolicy: TriageUnmatchedPolicy;
  rules: Record<string, TriageRuleInput>;
  trashPaths: string[];
}

interface FloatingAnchor {
  top: number;
  left: number;
  openUp?: boolean;
}

interface PreviewTarget {
  url: string;
  mediaType: 'video' | 'image';
  title: string;
  subtitle?: string;
  rect: DOMRect | null;
}

const QUICK_DOMAINS: { label: string; domainId?: string }[] = [
  { label: '婚礼全天', domainId: 'wedding_story' },
  { label: '生日跟拍' },
  { label: '活动拍摄' },
  { label: '拍摄幕后', domainId: 'bts_grit' },
];

const DRAFT_PREFIX = 'yunyu-triage-draft:';

function draftStorageKey(dirPath: string): string {
  return `${DRAFT_PREFIX}${dirPath}`;
}

function readStoredDraft(dirPath: string): StoredTriageDraft | null {
  try {
    const raw = preferences.getItem(draftStorageKey(dirPath));
    if (!raw) return null;
    const parsed = JSON.parse(raw) as StoredTriageDraft;
    if (!parsed || typeof parsed !== 'object') return null;
    const ruleCount = Object.keys(parsed.rules || {}).length;
    const trashCount = Array.isArray(parsed.trashPaths) ? parsed.trashPaths.length : 0;
    if (ruleCount === 0 && trashCount === 0 && !parsed.defaultDomain && !(parsed.defaultTags?.length)) {
      return null;
    }
    return parsed;
  } catch {
    return null;
  }
}

function writeStoredDraft(dirPath: string, draft: StoredTriageDraft): void {
  try {
    preferences.setItem(draftStorageKey(dirPath), JSON.stringify(draft));
  } catch {
    // Ignore quota errors
  }
}

function clearStoredDraft(dirPath: string): void {
  try {
    preferences.removeItem(draftStorageKey(dirPath));
  } catch {
    // Ignore storage errors
  }
}

function computeAnchor(el: HTMLElement, menuWidth = 240, menuHeight = 320): FloatingAnchor {
  const rect = el.getBoundingClientRect();
  const openUp = rect.bottom + menuHeight > window.innerHeight - 16 && rect.top > menuHeight;
  const left = Math.max(12, Math.min(rect.left, window.innerWidth - menuWidth - 12));
  const top = openUp ? Math.max(64, rect.top - 6) : Math.min(rect.bottom + 6, window.innerHeight - 24);
  return { top, left, openUp };
}

function parseTagText(raw: string): string[] {
  return Array.from(
    new Set(
      raw
        .split(/[\s,，#]+/)
        .map((s) => s.trim())
        .filter(Boolean),
    ),
  );
}

export function MountTriageModal({
  open,
  targetPath = null,
  targetRootId = null,
  taxonomy,
  onRefreshBootstrap,
  onCommitted,
  onToast,
  onBatch, onClose,
}: MountTriageModalProps) {
  const [session, setSession] = useState<TriageSession | null>(null);
  const [sessionLoading, setSessionLoading] = useState(false);
  const [sessionError, setSessionError] = useState<string | null>(null);
  const [step, setStep] = useState<1 | 2>(1);

  // Local mirror of taxonomy so newly created domains are immediately selectable without async race
  const [localDomains, setLocalDomains] = useState<TaxonomyDomain[]>(taxonomy);
  useEffect(() => {
    setLocalDomains((prev) => {
      const merged = new Map<string, TaxonomyDomain>();
      for (const d of taxonomy) merged.set(d.id, d);
      for (const d of prev) {
        if (!merged.has(d.id)) merged.set(d.id, d);
      }
      return Array.from(merged.values());
    });
  }, [taxonomy]);

  // Step 1 & global defaults
  const [defaultDomain, setDefaultDomain] = useState<string | null>(null);
  const [defaultTagText, setDefaultTagText] = useState('');
  const [unmatchedPolicy, setUnmatchedPolicy] = useState<TriageUnmatchedPolicy>('include');
  const [step1NewDomainOpen, setStep1NewDomainOpen] = useState(false);
  const [step1NewDomainName, setStep1NewDomainName] = useState('');
  const [creatingDomain, setCreatingDomain] = useState(false);

  // Step 2 browsing & rules
  const [currentPath, setCurrentPath] = useState('');
  const [autoExpandedPath, setAutoExpandedPath] = useState<string | null>(null);
  const [entriesByPath, setEntriesByPath] = useState<Record<string, TriageEntry[]>>({});
  const [entriesLoading, setEntriesLoading] = useState(false);
  const [draftRules, setDraftRules] = useState<Record<string, TriageRuleInput>>({});
  const [reviewPaths, setReviewPaths] = useState<string[]>([]);
  const [trashPaths, setTrashPaths] = useState<Set<string>>(new Set());
  const [isDirty, setIsDirty] = useState(false);
  const [savedDraftOffer, setSavedDraftOffer] = useState<StoredTriageDraft | null>(null);

  // Filter, search, selection, focus
  const [filterTab, setFilterTab] = useState<FilterTab>('all');
  const [searchText, setSearchText] = useState('');
  const [autoSamplePending, setAutoSamplePending] = useState(false);
  const [selectedPaths, setSelectedPaths] = useState<Set<string>>(new Set());
  const [focusedRelPath, setFocusedRelPath] = useState<string | null>(null);

  // 4-frame sampling state
  const [expandedSamples, setExpandedSamples] = useState<Set<string>>(new Set());
  const [samplesByPath, setSamplesByPath] = useState<Record<string, TriageSample[]>>({});
  const [loadingSamples, setLoadingSamples] = useState<Set<string>>(new Set());

  // Popovers & secondary inline views (zero nested modals)
  const [domainPopover, setDomainPopover] = useState<{
    relPath: string;
    entryType: 'dir' | 'file';
    anchor: FloatingAnchor;
    batch?: boolean;
  } | null>(null);
  const [popoverNewDomainOpen, setPopoverNewDomainOpen] = useState(false);
  const [popoverNewDomainName, setPopoverNewDomainName] = useState('');

  const [tagPopover, setTagPopover] = useState<{
    relPath: string;
    entryType: 'dir' | 'file';
    anchor: FloatingAnchor;
  } | null>(null);
  const [tagPopoverDraft, setTagPopoverDraft] = useState('');
  const [fileTagInputs, setFileTagInputs] = useState<Record<string, string>>({});

  const [trashConfirmOpen, setTrashConfirmOpen] = useState(false);
  const [exitConfirmOpen, setExitConfirmOpen] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [acceptingSuggestions, setAcceptingSuggestions] = useState(false);
  const [previewTarget, setPreviewTarget] = useState<PreviewTarget | null>(null);

  const rowRefs = useRef<Record<string, HTMLDivElement | null>>({});

  const domainMap = useMemo(() => {
    const map = new Map<string, TaxonomyDomain>();
    for (const d of localDomains) map.set(d.id, d);
    return map;
  }, [localDomains]);

  const ensureDomainByLabel = useCallback(
    async (label: string): Promise<string | null> => {
      const clean = label.trim();
      if (!clean) return null;
      const existing = localDomains.find((d) => d.label === clean || d.id === clean);
      if (existing) return existing.id;
      try {
        const created = await api.createDomain({ label: clean });
        setLocalDomains((prev) => (prev.some((d) => d.id === created.id) ? prev : [...prev, created]));
        void onRefreshBootstrap();
        return created.id;
      } catch (err) {
        // In case domain already existed on backend, refresh and check again
        onToast(`创建类别「${clean}」失败：${err instanceof Error ? err.message : String(err)}`);
        return null;
      }
    },
    [localDomains, onRefreshBootstrap, onToast],
  );

  const loadDirectoryEntries = useCallback(
    async (sid: string, relPath: string) => {
      setEntriesLoading(true);
      try {
        const res = await api.listTriageEntries(sid, relPath);
        setAutoExpandedPath(res.auto_expanded_path);
        setEntriesByPath((prev) => ({ ...prev, [relPath]: res.entries }));
        setDraftRules((prev) => {
          let changed = false;
          const next = { ...prev };
          for (const entry of res.entries) {
            if (entry.rule && !next[entry.rel_path]) {
              next[entry.rel_path] = {
                rel_path: entry.rule.rel_path,
                entry_type: entry.rule.entry_type,
                action: entry.rule.action,
                domain_group: entry.rule.domain_group ?? null,
                tags: entry.rule.tags || [],
              };
              changed = true;
            }
          }
          return changed ? next : prev;
        });
      } catch (err) {
        onToast(`读取目录条目失败：${err instanceof Error ? err.message : String(err)}`);
      } finally {
        setEntriesLoading(false);
      }
    },
    [onToast],
  );

  // Initialize triage session whenever modal opens
  useEffect(() => {
    if (!open) return;
    if (!targetPath && !targetRootId) return;

    let cancelled = false;
    setSession(null);
    setSessionError(null);
    setSessionLoading(true);
    setStep(targetRootId ? 2 : 1);
    setCurrentPath('');
    setAutoExpandedPath(null);
    setEntriesByPath({});
    setDraftRules({});
    setTrashPaths(new Set());
    setReviewPaths([]);
    setIsDirty(false);
    setFilterTab('all');
    setSearchText('');
    setSelectedPaths(new Set());
    setFocusedRelPath(null);
    setExpandedSamples(new Set());
    setSamplesByPath({});
    setTrashConfirmOpen(false);
    setExitConfirmOpen(false);
    setDomainPopover(null);
    setTagPopover(null);
    setPreviewTarget(null);
    setSavedDraftOffer(null);

    void (async () => {
      try {
        const created = await api.createTriageSession(
          targetRootId ? { root_id: targetRootId } : { path: targetPath },
        );
        if (cancelled) return;
        setSession(created);
        setDefaultDomain(created.default_domain);
        setDefaultTagText((created.default_tags || []).join(' '));
        setUnmatchedPolicy(created.root_id ? created.unmatched_policy : 'include');

        const existingDraft = readStoredDraft(created.path);
        if (existingDraft?.identity && existingDraft.identity !== created.identity) {
          onToast('目录身份已改变，原草稿已保留，请重新核实文件');
        } else if (existingDraft) {
          setSavedDraftOffer(existingDraft);
        }

        // If already mounted (re-entering triage) go directly to step 2 and load entries
        if (created.root_id) {
          setStep(2);
          void loadDirectoryEntries(created.session_id, '');
        }
      } catch (err) {
        if (!cancelled) {
          setSessionError(err instanceof Error ? err.message : String(err));
        }
      } finally {
        if (!cancelled) setSessionLoading(false);
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [open, targetPath, targetRootId, loadDirectoryEntries]);

  // Desktop preferences survive random static-server ports.
  useEffect(() => {
    if (!open || !session || !isDirty) return;
    writeStoredDraft(session.path, {
      identity: session.identity,
      updatedAt: Date.now(),
      defaultDomain,
      defaultTags: parseTagText(defaultTagText),
      unmatchedPolicy,
      rules: draftRules,
      trashPaths: Array.from(new Set([...reviewPaths, ...trashPaths])),
    });
  }, [open, session, isDirty, defaultDomain, defaultTagText, unmatchedPolicy, draftRules, trashPaths, reviewPaths]);

  const currentEntries = entriesByPath[currentPath] || [];

  const getEffectiveRule = useCallback(
    (entry: TriageEntry): {
      decided: boolean;
      action: TriageAction;
      domainGroup: string | null;
      tags: string[];
    } => {
      const local = draftRules[entry.rel_path];
      if (local) {
        return {
          decided: true,
          action: local.action,
          domainGroup: local.domain_group ?? null,
          tags: local.tags || [],
        };
      }
      if (entry.rule) {
        return {
          decided: true,
          action: entry.rule.action,
          domainGroup: entry.rule.domain_group ?? null,
          tags: entry.rule.tags || [],
        };
      }
      return {
        decided: false,
        action: 'pending',
        domainGroup: null,
        tags: [],
      };
    },
    [draftRules],
  );

  const upsertRule = useCallback(
    (
      relPath: string,
      entryType: 'dir' | 'file',
      patch: Partial<Pick<TriageRuleInput, 'action' | 'domain_group' | 'tags'>>,
    ) => {
      setDraftRules((prev) => {
        const cur = prev[relPath] || {
          rel_path: relPath,
          entry_type: entryType,
          action: 'pending' as TriageAction,
          domain_group: null,
          tags: [],
        };
        const nextAction = patch.action ?? cur.action;
        const nextRule: TriageRuleInput = {
          rel_path: relPath,
          entry_type: entryType,
          action: nextAction,
          domain_group:
            patch.domain_group !== undefined
              ? patch.domain_group
              : nextAction === 'exclude'
                ? null
                : cur.domain_group ?? null,
          tags: patch.tags !== undefined ? patch.tags : cur.tags || [],
        };
        return { ...prev, [relPath]: nextRule };
      });
      if (patch.action && patch.action !== 'exclude') {
        setTrashPaths((prev) => {
          if (!prev.has(relPath)) return prev;
          const next = new Set(prev);
          next.delete(relPath);
          return next;
        });
      }
      setIsDirty(true);
    },
    [],
  );

  const toggleTrashMark = useCallback((entry: TriageEntry) => {
    if (entry.in_use_by_projects.length > 0) {
      onToast(`「${entry.name}」已被工程引用，无法加入清理清单`);
      return;
    }
    setTrashPaths((prev) => {
      const next = new Set(prev);
      if (next.has(entry.rel_path)) next.delete(entry.rel_path);
      else next.add(entry.rel_path);
      return next;
    });
    setIsDirty(true);
  }, [onToast]);

  const enterStep2 = useCallback(() => {
    if (!session) return;
    setStep(2);
    if (!session.root_id) {
      setUnmatchedPolicy('pending');
    }
    if (!entriesByPath['']) {
      void loadDirectoryEntries(session.session_id, '');
    }
  }, [session, entriesByPath, loadDirectoryEntries]);

  const navigateTo = useCallback(
    (relPath: string) => {
      if (!session) return;
      setCurrentPath(relPath);
      setFilterTab('all');
      setSearchText('');
      setSelectedPaths(new Set());
      setFocusedRelPath(null);
      setDomainPopover(null);
      setTagPopover(null);
      void loadDirectoryEntries(session.session_id, relPath);
    },
    [session, loadDirectoryEntries],
  );

  const fetchSampleForEntry = useCallback(
    async (relPath: string) => {
      if (!session) return;
      if (samplesByPath[relPath] || loadingSamples.has(relPath)) return;
      setLoadingSamples((prev) => {
        const next = new Set(prev);
        next.add(relPath);
        return next;
      });
      try {
        const list = await api.sampleTriage(session.session_id, relPath, 4);
        setSamplesByPath((prev) => ({ ...prev, [relPath]: list }));
      } catch (err) {
        onToast(`抽样失败：${err instanceof Error ? err.message : String(err)}`);
      } finally {
        setLoadingSamples((prev) => {
          const next = new Set(prev);
          next.delete(relPath);
          return next;
        });
      }
    },
    [session, samplesByPath, loadingSamples, onToast],
  );

  const toggleSampleRow = useCallback(
    (relPath: string) => {
      setExpandedSamples((prev) => {
        const next = new Set(prev);
        if (next.has(relPath)) {
          next.delete(relPath);
        } else {
          next.add(relPath);
          void fetchSampleForEntry(relPath);
        }
        return next;
      });
    },
    [fetchSampleForEntry],
  );

  // High-confidence suggestions in current directory (only undecided items)
  const highConfThemes = useMemo(
    () =>
      currentEntries.filter((e) => {
        const eff = getEffectiveRule(e);
        return !eff.decided && e.action === 'include' && e.confidence === 'high' && e.reason === 'theme';
      }),
    [currentEntries, getEffectiveRule],
  );

  const highConfPortraits = useMemo(
    () =>
      currentEntries.filter((e) => {
        const eff = getEffectiveRule(e);
        return !eff.decided && e.action === 'exclude' && e.confidence === 'high' && e.reason === 'portrait';
      }),
    [currentEntries, getEffectiveRule],
  );

  const handleAcceptHighConfidence = useCallback(async () => {
    if (acceptingSuggestions) return;
    if (highConfThemes.length === 0 && highConfPortraits.length === 0) return;
    setAcceptingSuggestions(true);
    try {
      const labelToDomainId = new Map<string, string>();
      for (const d of localDomains) labelToDomainId.set(d.label, d.id);

      const missingLabels = Array.from(
        new Set(
          highConfThemes
            .filter((e) => !e.suggested_domain && e.suggested_domain_label)
            .map((e) => e.suggested_domain_label as string)
            .filter((lbl) => !labelToDomainId.has(lbl)),
        ),
      );

      let createdCount = 0;
      for (const label of missingLabels) {
        const id = await ensureDomainByLabel(label);
        if (id) {
          labelToDomainId.set(label, id);
          createdCount += 1;
        }
      }

      setDraftRules((prev) => {
        const next = { ...prev };
        for (const e of highConfThemes) {
          const resolvedId =
            e.suggested_domain ||
            (e.suggested_domain_label ? labelToDomainId.get(e.suggested_domain_label) ?? null : null);
          next[e.rel_path] = {
            rel_path: e.rel_path,
            entry_type: e.entry_type,
            action: 'include',
            domain_group: resolvedId,
            tags: prev[e.rel_path]?.tags || [],
          };
        }
        for (const e of highConfPortraits) {
          next[e.rel_path] = {
            rel_path: e.rel_path,
            entry_type: e.entry_type,
            action: 'exclude',
            domain_group: null,
            tags: prev[e.rel_path]?.tags || [],
          };
        }
        return next;
      });
      setIsDirty(true);
      setFilterTab('pending');
      onToast(
        `已采纳 ${highConfThemes.length} 个主题夹与 ${highConfPortraits.length} 个疑似旧写真（仅设为不挂载）${
          createdCount > 0 ? `，并新建 ${createdCount} 个自定义大类` : ''
        }`,
      );
    } finally {
      setAcceptingSuggestions(false);
    }
  }, [
    acceptingSuggestions,
    highConfThemes,
    highConfPortraits,
    localDomains,
    ensureDomainByLabel,
    onToast,
  ]);

  // Filter counts & filtered list
  const filterCounts = useMemo(() => {
    let pending = 0;
    let portrait = 0;
    let included = 0;
    let excluded = 0;
    for (const e of currentEntries) {
      const eff = getEffectiveRule(e);
      if (e.reason === 'portrait') portrait += 1;
      if (eff.decided) {
        if (eff.action === 'include') included += 1;
        else if (eff.action === 'exclude') excluded += 1;
        else pending += 1;
      } else if (e.action === 'pending') {
        pending += 1;
      }
    }
    return { all: currentEntries.length, pending, portrait, included, excluded };
  }, [currentEntries, getEffectiveRule]);

  const filteredEntries = useMemo(() => {
    const q = searchText.trim().toLowerCase();
    return currentEntries.filter((e) => {
      if (q && !e.name.toLowerCase().includes(q) && !e.rel_path.toLowerCase().includes(q)) {
        return false;
      }
      const eff = getEffectiveRule(e);
      if (filterTab === 'all') return true;
      if (filterTab === 'pending') return eff.decided ? eff.action === 'pending' : e.action === 'pending';
      if (filterTab === 'portrait') return e.reason === 'portrait';
      if (filterTab === 'included') return eff.decided && eff.action === 'include';
      if (filterTab === 'excluded') return eff.decided && eff.action === 'exclude';
      return true;
    });
  }, [currentEntries, filterTab, searchText, getEffectiveRule]);

  const filteredDirs = useMemo(
    () => filteredEntries.filter((e) => e.entry_type === 'dir'),
    [filteredEntries],
  );
  const filteredFiles = useMemo(
    () => filteredEntries.filter((e) => e.entry_type === 'file'),
    [filteredEntries],
  );

  // Auto-expand 4-frame sampling for pending directories when toggle is enabled
  useEffect(() => {
    if (!open || step !== 2 || !autoSamplePending || !session) return;
    const pendingDirs = filteredDirs
      .filter((e) => {
        const eff = getEffectiveRule(e);
        const isPending = eff.decided ? eff.action === 'pending' : e.action === 'pending';
        return isPending && e.media_count > 0;
      })
      .slice(0, 6);
    if (pendingDirs.length === 0) return;
    setExpandedSamples((prev) => {
      let changed = false;
      const next = new Set(prev);
      for (const dir of pendingDirs) {
        if (!next.has(dir.rel_path)) {
          next.add(dir.rel_path);
          changed = true;
        }
      }
      return changed ? next : prev;
    });
    for (const dir of pendingDirs) {
      void fetchSampleForEntry(dir.rel_path);
    }
  }, [open, step, autoSamplePending, session, filteredDirs, getEffectiveRule, fetchSampleForEntry]);

  // Request safe close (checks dirty state)
  const requestClose = useCallback(() => {
    if (submitting) return;
    if (isDirty) {
      setExitConfirmOpen(true);
    } else {
      onClose();
    }
  }, [isDirty, submitting, onClose]);

  // Keyboard speed-triage & Escape handling
  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (previewTarget) return; // QuickLook handles Escape/Space in capture phase

      const target = e.target as HTMLElement | null;
      const inEditable =
        target &&
        (target.tagName === 'INPUT' ||
          target.tagName === 'TEXTAREA' ||
          target.tagName === 'SELECT' ||
          target.isContentEditable);

      if (e.key === 'Escape') {
        e.preventDefault();
        if (domainPopover || tagPopover) {
          setDomainPopover(null);
          setTagPopover(null);
          setPopoverNewDomainOpen(false);
          return;
        }
        if (trashConfirmOpen) {
          setTrashConfirmOpen(false);
          return;
        }
        if (exitConfirmOpen) {
          setExitConfirmOpen(false);
          return;
        }
        requestClose();
        return;
      }

      if (step !== 2 || inEditable || trashConfirmOpen || exitConfirmOpen || domainPopover || tagPopover) {
        return;
      }

      if (filteredEntries.length === 0) return;
      const idx = focusedRelPath
        ? filteredEntries.findIndex((item) => item.rel_path === focusedRelPath)
        : -1;

      if (e.key === 'ArrowDown') {
        e.preventDefault();
        const nextIdx = idx < filteredEntries.length - 1 ? idx + 1 : 0;
        const nextPath = filteredEntries[nextIdx].rel_path;
        setFocusedRelPath(nextPath);
        rowRefs.current[nextPath]?.scrollIntoView({ block: 'nearest' });
      } else if (e.key === 'ArrowUp') {
        e.preventDefault();
        const prevIdx = idx > 0 ? idx - 1 : filteredEntries.length - 1;
        const prevPath = filteredEntries[prevIdx].rel_path;
        setFocusedRelPath(prevPath);
        rowRefs.current[prevPath]?.scrollIntoView({ block: 'nearest' });
      } else if (idx >= 0) {
        const entry = filteredEntries[idx];
        if (e.code === 'Space') {
          e.preventDefault();
          if (entry.entry_type === 'dir') {
            if (entry.media_count > 0) toggleSampleRow(entry.rel_path);
          } else if (session) {
            setPreviewTarget({
              url: triageStreamUrl(session.session_id, entry.rel_path),
              mediaType: entry.media_type === 'image' ? 'image' : 'video',
              title: entry.name,
              subtitle: entry.rel_path,
              rect: rowRefs.current[entry.rel_path]?.getBoundingClientRect() ?? null,
            });
          }
        } else if (e.key === 'x' || e.key === 'X') {
          e.preventDefault();
          upsertRule(entry.rel_path, entry.entry_type, { action: 'exclude', domain_group: null });
        } else if (e.key === 'Enter' && entry.entry_type === 'dir') {
          e.preventDefault();
          navigateTo(entry.rel_path);
        }
      }
    };

    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [
    open,
    step,
    previewTarget,
    domainPopover,
    tagPopover,
    trashConfirmOpen,
    exitConfirmOpen,
    filteredEntries,
    focusedRelPath,
    session,
    requestClose,
    toggleSampleRow,
    upsertRule,
    navigateTo,
  ]);

  // Close floating popovers on outside click
  useEffect(() => {
    if (!domainPopover && !tagPopover) return;
    const onDown = (e: MouseEvent) => {
      const target = e.target as HTMLElement | null;
      if (target?.closest('[data-triage-popover="true"]')) return;
      setDomainPopover(null);
      setTagPopover(null);
      setPopoverNewDomainOpen(false);
    };
    window.addEventListener('mousedown', onDown);
    return () => window.removeEventListener('mousedown', onDown);
  }, [domainPopover, tagPopover]);

  // Bottom bar summary statistics
  const bottomSummary = useMemo(() => {
    const dirMap = new Map<string, TriageAction>();
    const rootEntries = entriesByPath[''] || [];
    for (const e of rootEntries) {
      if (e.entry_type === 'dir') {
        const eff = getEffectiveRule(e);
        dirMap.set(e.rel_path, eff.decided ? eff.action : 'pending');
      }
    }
    let fileRulesCount = 0;
    for (const rule of Object.values(draftRules)) {
      if (rule.entry_type === 'dir') {
        dirMap.set(rule.rel_path, rule.action);
      } else {
        fileRulesCount += 1;
      }
    }
    let includeDirs = 0;
    let pendingDirs = 0;
    let excludeDirs = 0;
    for (const action of dirMap.values()) {
      if (action === 'include') includeDirs += 1;
      else if (action === 'exclude') excludeDirs += 1;
      else pendingDirs += 1;
    }
    return { includeDirs, pendingDirs, excludeDirs, fileRulesCount };
  }, [entriesByPath, draftRules, getEffectiveRule]);

  const entryMetaByRelPath = useMemo(() => {
    const map = new Map<string, TriageEntry>();
    for (const list of Object.values(entriesByPath)) {
      for (const item of list) map.set(item.rel_path, item);
    }
    return map;
  }, [entriesByPath]);

  // Commit Step 1 (whole folder mount)
  const handleStep1Commit = async () => {
    if (!session || submitting) return;
    setSubmitting(true);
    try {
      const res = await api.commitTriage(session.session_id, {
        default_domain: defaultDomain,
        default_tags: parseTagText(defaultTagText),
        unmatched_policy: 'include',
        rules: [],
        auto_scan: true,
      });
      clearStoredDraft(session.path);
      setIsDirty(false);
      onCommitted({
        sessionId: session.session_id,
        rootId: res.root_id,
        jobId: res.job_id,
        volume: session.volume,
        trashMovedCount: 0,
        trashBlocked: [],
      });
    } catch (err) {
      onToast(`挂载提交失败：${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setSubmitting(false);
    }
  };

  // Commit Step 2 (optional trash -> commit)
  const executeStep2Commit = async () => {
    if (!session || submitting) return;
    setSubmitting(true);
    try {
      let trashMovedCount = 0;
      let trashBlocked: TriageBlockedItem[] = [];

      if (trashPaths.size > 0) {
        const trashRes = await api.trashTriage(
          session.session_id,
          Array.from(trashPaths),
          session.volume.recommended_delete_mode,
        );
        trashMovedCount = trashRes.moved.length;
        trashBlocked = trashRes.blocked;
        if (trashRes.blocked.length > 0) {
          const names = trashRes.blocked
            .map((b) => `${b.rel_path}（被「${b.in_use_by_projects.join('、')}」引用）`)
            .join('；');
          onToast(`已拦截受工程保护项：${names}`);
        }
        if (trashRes.failed.length > 0) {
          onToast(
            `部分项目清理失败：${trashRes.failed.map((f) => `${f.rel_path}(${f.error})`).join('；')}`,
          );
        }
      }

      const rulesPayload: TriageRuleInput[] = Object.values(draftRules).map((r) => ({
        rel_path: r.rel_path,
        entry_type: r.entry_type,
        action: r.action,
        domain_group: r.domain_group ?? null,
        tags: r.tags || [],
      }));

      const res = await api.commitTriage(session.session_id, {
        default_domain: defaultDomain,
        default_tags: parseTagText(defaultTagText),
        unmatched_policy: unmatchedPolicy,
        rules: rulesPayload,
        auto_scan: true,
      });
      clearStoredDraft(session.path);
      setIsDirty(false);
      setTrashConfirmOpen(false);
      onCommitted({
        sessionId: session.session_id,
        rootId: res.root_id,
        jobId: res.job_id,
        volume: session.volume,
        trashMovedCount,
        trashBlocked,
      });
    } catch (err) {
      onToast(`应用分拣失败：${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setSubmitting(false);
    }
  };

  const handleStep2SubmitClick = () => {
    if (trashPaths.size > 0) {
      setTrashConfirmOpen(true);
    } else {
      void executeStep2Commit();
    }
  };

  const handleRestoreDraft = () => {
    if (!savedDraftOffer) return;
    setDefaultDomain(savedDraftOffer.defaultDomain);
    setDefaultTagText((savedDraftOffer.defaultTags || []).join(' '));
    setUnmatchedPolicy(savedDraftOffer.unmatchedPolicy);
    setDraftRules(savedDraftOffer.rules || {});
    // A pathname alone cannot authorize a future move. Re-select against live entries.
    setTrashPaths(new Set());
    setReviewPaths(savedDraftOffer.trashPaths || []);
    if (savedDraftOffer.trashPaths?.length) {
      onToast(`已保留 ${savedDraftOffer.trashPaths.length} 项旧清单供核对，需重新选择才会清理`);
    }
    setIsDirty(true);
    setSavedDraftOffer(null);
    if (step === 1 && session) {
      setStep(2);
      if (!entriesByPath['']) {
        void loadDirectoryEntries(session.session_id, '');
      }
    }
    onToast('已恢复上次未完成的分拣草稿');
  };

  const handleCreateStep1Domain = async () => {
    const clean = step1NewDomainName.trim();
    if (!clean || creatingDomain) return;
    setCreatingDomain(true);
    try {
      const id = await ensureDomainByLabel(clean);
      if (id) {
        setDefaultDomain(id);
        setStep1NewDomainName('');
        setStep1NewDomainOpen(false);
        onToast(`已新建大类「${clean}」`);
      }
    } finally {
      setCreatingDomain(false);
    }
  };

  const applySelectedRule = (patch: Partial<TriageRuleInput>) => {
    for (const path of selectedPaths) {
      upsertRule(path, entryMetaByRelPath.get(path)?.entry_type || 'dir', patch);
    }
    setSelectedPaths(new Set());
  };

  const applyPopoverRule = (patch: Partial<TriageRuleInput>) => {
    if (!domainPopover) return;
    if (domainPopover.batch) applySelectedRule(patch);
    else upsertRule(domainPopover.relPath, domainPopover.entryType, patch);
    setDomainPopover(null);
  };

  const addPopoverTags = () => {
    if (!tagPopover || !tagPopoverDraft.trim()) return;
    const rule = draftRules[tagPopover.relPath];
    upsertRule(tagPopover.relPath, tagPopover.entryType, {
      action: rule?.action === 'exclude' ? 'exclude' : 'include',
      tags: Array.from(new Set([...(rule?.tags || []), ...parseTagText(tagPopoverDraft)])),
    });
    setTagPopoverDraft('');
  };

  const handleCreatePopoverDomain = async () => {
    const clean = popoverNewDomainName.trim();
    if (!clean || creatingDomain || !domainPopover) return;
    setCreatingDomain(true);
    try {
      const id = await ensureDomainByLabel(clean);
      if (id) {
        applyPopoverRule({ action: 'include', domain_group: id });
        setPopoverNewDomainName('');
        setPopoverNewDomainOpen(false);
        onToast(`已新建大类「${clean}」并归类`);
      }
    } finally {
      setCreatingDomain(false);
    }
  };

  const handleQuickAssign = async (
    entry: TriageEntry,
    preset: { domainId?: string; label: string },
  ) => {
    const resolvedId = preset.domainId
      ? preset.domainId
      : await ensureDomainByLabel(preset.label);
    if (resolvedId) {
      upsertRule(entry.rel_path, entry.entry_type, { action: 'include', domain_group: resolvedId });
    }
  };

  const breadcrumbSegments = useMemo(() => {
    if (!currentPath) return [];
    const parts = currentPath.split('/').filter(Boolean);
    return parts.map((name, idx) => ({
      name,
      relPath: parts.slice(0, idx + 1).join('/'),
    }));
  }, [currentPath]);

  const currentFolderMeta = currentPath ? entryMetaByRelPath.get(currentPath) : null;
  const currentFolderRule = currentPath ? draftRules[currentPath] : null;

  const renderStatusPillLabel = (entry: TriageEntry): { text: string; variant: string } => {
    const eff = getEffectiveRule(entry);
    if (eff.decided) {
      if (eff.action === 'include') {
        const label = eff.domainGroup ? domainMap.get(eff.domainGroup)?.label || eff.domainGroup : '已纳入';
        return { text: label, variant: 'included' };
      }
      if (eff.action === 'exclude') {
        return { text: '不挂载', variant: 'excluded' };
      }
      return { text: '暂缓待判', variant: 'pending' };
    }
    if (entry.confidence === 'high' && entry.action === 'include' && entry.suggested_domain_label) {
      return { text: `建议：${entry.suggested_domain_label}`, variant: 'suggest-include' };
    }
    if (entry.confidence === 'high' && entry.action === 'exclude') {
      return { text: '建议：不挂载', variant: 'suggest-exclude' };
    }
    if (entry.confidence === 'conflict') {
      return { text: '待确认类别', variant: 'conflict' };
    }
    return { text: '待判断', variant: 'pending' };
  };

  return (
    <>
      <AnimatePresence>
        {open && (
          <motion.div
            className="modal-backdrop"
            style={{ zIndex: 85 }}
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.16 }}
            data-testid="mount-triage-modal"
          >
            <motion.div
              className="modal-panel triage-modal-panel"
              animate={{
                width: step === 1 ? 'min(540px, 94vw)' : 'min(1080px, 95vw)',
                height: step === 1 ? 'auto' : 'min(86vh, 780px)',
                opacity: 1,
                scale: 1,
              }}
              initial={{
                width: targetRootId ? 'min(1080px, 95vw)' : 'min(540px, 94vw)',
                opacity: 0,
                scale: 0.96,
              }}
              exit={{ opacity: 0, scale: 0.96 }}
              transition={{ type: 'spring', stiffness: 320, damping: 32 }}
              onClick={(e) => e.stopPropagation()}
            >
              {/* Header */}
              <div className="modal-header triage-header">
                {session?.root_id && onBatch && <button className="btn btn-sm" onClick={()=>session.root_id&&onBatch(session.root_id,currentPath)}>已索引目录准入</button>}
                <div style={{ display: 'flex', alignItems: 'center', gap: 10, minWidth: 0 }}>
                  {step === 2 && !session?.root_id && !trashConfirmOpen && (
                    <button
                      type="button"
                      className="btn btn-ghost btn-icon"
                      title="返回根目录速判"
                      onClick={() => setStep(1)}
                    >
                      <ArrowLeft size={16} />
                    </button>
                  )}
                  <div style={{ minWidth: 0 }}>
                    {step === 1 || !session ? (
                      <div className="font-serif" style={{ fontSize: 17, fontWeight: 600 }}>
                        挂载预审 · {session?.label || '正在读取目录…'}
                      </div>
                    ) : (
                      <nav
                        className="triage-breadcrumbs"
                        aria-label="目录面包屑"
                        data-testid="triage-breadcrumbs"
                      >
                        <button
                          type="button"
                          className="triage-crumb-btn"
                          data-active={currentPath === ''}
                          onClick={() => navigateTo('')}
                        >
                          {session.label}
                        </button>
                        {breadcrumbSegments.map((seg, i) => (
                          <span key={seg.relPath} style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                            <CaretRight size={12} color="var(--ink-muted)" />
                            <button
                              type="button"
                              className="triage-crumb-btn"
                              data-active={i === breadcrumbSegments.length - 1}
                              onClick={() => navigateTo(seg.relPath)}
                            >
                              {seg.name}
                            </button>
                          </span>
                        ))}
                      </nav>
                    )}
                    {session && (
                      <div
                        className="font-mono"
                        style={{
                          fontSize: 11,
                          color: 'var(--ink-muted)',
                          overflow: 'hidden',
                          textOverflow: 'ellipsis',
                          whiteSpace: 'nowrap',
                          maxWidth: step === 1 ? 390 : 620,
                        }}
                        title={session.path}
                      >
                        {session.path}
                      </div>
                    )}
                  </div>
                </div>

                <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexShrink: 0 }}>
                  {session && (
                    <span
                      className={`badge ${session.volume.trash_supported ? 'badge-ok' : 'badge-amber'}`}
                      data-testid="triage-volume-badge"
                    >
                      {session.volume.trash_supported ? (
                        <>
                          <HardDrives size={12} /> 本机卷 · 支持 macOS 废纸篓
                        </>
                      ) : (
                        <>
                          <ShieldCheck size={12} /> 网络共享盘 SMB · 安全隔离回收模式
                        </>
                      )}
                    </span>
                  )}
                  <button
                    type="button"
                    className="btn btn-ghost btn-icon"
                    title="关闭（Esc）"
                    onClick={requestClose}
                    data-testid="btn-triage-close"
                  >
                    <X size={16} />
                  </button>
                </div>
              </div>

              {/* Inline unsaved-changes confirmation strip (zero nested modals) */}
              {exitConfirmOpen && (
                <div className="triage-inline-alert" data-testid="triage-exit-confirm">
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 12.5 }}>
                    <WarningCircle size={16} weight="fill" color="var(--status-warn)" />
                    <span>存在未保存的分拣修改（草稿已自动暂存，下次打开可一键恢复）</span>
                  </div>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                    <button
                      type="button"
                      className="btn btn-sm"
                      onClick={() => setExitConfirmOpen(false)}
                    >
                      继续分拣
                    </button>
                    <button
                      type="button"
                      className="btn btn-sm"
                      onClick={() => {
                        setExitConfirmOpen(false);
                        onClose();
                      }}
                    >
                      暂存草稿并退出
                    </button>
                    <button
                      type="button"
                      className="btn btn-danger btn-sm"
                      onClick={() => {
                        if (session) clearStoredDraft(session.path);
                        setIsDirty(false);
                        setExitConfirmOpen(false);
                        onClose();
                      }}
                    >
                      放弃修改并退出
                    </button>
                  </div>
                </div>
              )}

              {reviewPaths.length > 0 && !trashConfirmOpen && (
                <details data-testid="triage-review-only" style={{ padding: '6px 16px', maxHeight: 120, overflow: 'auto' }}>
                  <summary>旧清理单仅供核对（{reviewPaths.length} 项），请在当前目录重新选择</summary>
                  {reviewPaths.map(path => {
                    const parent = path.slice(0, Math.max(0, path.lastIndexOf('/')));
                    const entries = entriesByPath[parent];
                    const entry = entries?.find(item => item.rel_path === path);
                    const status = !entries ? '请打开所在目录核对' : !entry ? '当前列表未找到' :
                      entry.in_use_by_projects.length ? `工程占用：${entry.in_use_by_projects.join('、')}` :
                      trashPaths.has(path) ? '已重新选择' : '未选择';
                    return <div key={path}>{path} · {status}</div>;
                  })}
                  <button type="button" className="btn btn-ghost btn-sm" onClick={() => setReviewPaths([])}>
                    收起并移除旧清单
                  </button>
                </details>
              )}

              {/* Draft recovery banner */}
              {savedDraftOffer && session && !trashConfirmOpen && (
                <div className="triage-inline-alert" data-testid="triage-draft-banner">
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 12.5 }}>
                    <Sparkle size={15} weight="fill" color="var(--accent-amber)" />
                    <span>
                      发现上次未完成的分拣草稿（{Object.keys(savedDraftOffer.rules || {}).length} 条规则
                      {savedDraftOffer.trashPaths?.length
                        ? ` · ${savedDraftOffer.trashPaths.length} 项待清理`
                        : ''}
                      ）
                    </span>
                  </div>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                    <button
                      type="button"
                      className="btn btn-soft-amber btn-sm"
                      onClick={handleRestoreDraft}
                    >
                      一键恢复草稿
                    </button>
                    <button
                      type="button"
                      className="btn btn-ghost btn-sm"
                      onClick={() => {
                        clearStoredDraft(session.path);
                        setSavedDraftOffer(null);
                      }}
                    >
                      忽略
                    </button>
                  </div>
                </div>
              )}

              {/* Loading / Error */}
              {sessionLoading ? (
                <div style={{ padding: 56, textAlign: 'center', color: 'var(--ink-muted)' }}>
                  正在快速探测目录与卷类型…
                </div>
              ) : sessionError ? (
                <div style={{ padding: 40, textAlign: 'center', display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 12 }}>
                  <WarningCircle size={32} color="var(--status-danger)" />
                  <div style={{ fontWeight: 600 }}>无法打开挂载预审</div>
                  <div style={{ fontSize: 12.5, color: 'var(--ink-secondary)' }}>{sessionError}</div>
                  <button type="button" className="btn btn-sm" onClick={onClose}>
                    关闭
                  </button>
                </div>
              ) : session && step === 1 ? (
                /* ================= STEP 1: Root Quick-Judge Card (540px) ================= */
                <div className="modal-body triage-step1-body" data-testid="triage-step1">
                  <div className="triage-step1-stats">
                    <div className="triage-stat-pill">
                      <Folder size={14} color="var(--accent-amber)" />
                      <span>
                        <strong className="font-mono">{session.summary.directories}</strong> 个子文件夹
                      </span>
                    </div>
                    <div className="triage-stat-pill">
                      <FilmStrip size={14} color="var(--accent-amber)" />
                      <span>
                        <strong className="font-mono">{session.summary.files}</strong> 个直属媒体
                      </span>
                    </div>
                    {session.summary.exclude > 0 && (
                      <div className="triage-stat-pill" style={{ color: 'var(--status-warn)' }}>
                        <span>
                          疑似旧写真 <strong className="font-mono">{session.summary.exclude}</strong>
                        </span>
                      </div>
                    )}
                  </div>

                  {/* Choice A: Whole folder mount */}
                  <div className="triage-choice-card">
                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 10 }}>
                      <div>
                        <div style={{ fontWeight: 600, fontSize: 14 }}>整夹归类并挂载</div>
                        <div style={{ fontSize: 12, color: 'var(--ink-secondary)' }}>
                          适合单一主题目录：统一指定类别后立即增量扫描入库
                        </div>
                      </div>
                    </div>

                    <div className="triage-domain-chips">
                      <button
                        type="button"
                        className="tag-chip"
                        data-active={defaultDomain === null}
                        onClick={() => {
                          setDefaultDomain(null);
                          setIsDirty(true);
                        }}
                      >
                        自动识别
                      </button>
                      {localDomains.map((d) => (
                        <button
                          key={d.id}
                          type="button"
                          className="tag-chip"
                          data-active={defaultDomain === d.id}
                          onClick={() => {
                            setDefaultDomain(d.id);
                            setIsDirty(true);
                          }}
                        >
                          {d.label}
                        </button>
                      ))}
                      {step1NewDomainOpen ? (
                        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                          <input
                            autoFocus
                            className="input"
                            style={{ width: 112, height: 26, padding: '2px 8px', fontSize: 12 }}
                            placeholder="新类别名"
                            value={step1NewDomainName}
                            onChange={(e) => setStep1NewDomainName(e.target.value)}
                            onKeyDown={(e) => {
                              if (e.key === 'Enter') {
                                e.preventDefault();
                                void handleCreateStep1Domain();
                              } else if (e.key === 'Escape') {
                                setStep1NewDomainOpen(false);
                              }
                            }}
                          />
                          <button
                            type="button"
                            className="btn btn-soft-amber btn-sm"
                            style={{ height: 26, padding: '0 8px' }}
                            disabled={creatingDomain || !step1NewDomainName.trim()}
                            onClick={() => void handleCreateStep1Domain()}
                          >
                            创建
                          </button>
                        </span>
                      ) : (
                        <button
                          type="button"
                          className="tag-chip"
                          style={{ borderStyle: 'dashed' }}
                          onClick={() => setStep1NewDomainOpen(true)}
                        >
                          <Plus size={11} /> 新建类别
                        </button>
                      )}
                    </div>

                    <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 12 }}>
                      <input
                        className="input"
                        style={{ flex: 1, height: 32, fontSize: 12.5 }}
                        placeholder="可选默认标签（空格或逗号分隔，如：25年春季 客片）"
                        value={defaultTagText}
                        onChange={(e) => {
                          setDefaultTagText(e.target.value);
                          setIsDirty(true);
                        }}
                      />
                      <button
                        type="button"
                        className={`btn btn-sm ${session.summary.directories >= 3 ? '' : 'btn-primary'}`}
                        style={{ height: 32 }}
                        disabled={submitting}
                        onClick={() => void handleStep1Commit()}
                        data-testid="btn-triage-mount-whole"
                      >
                        {submitting ? '正在挂载…' : '整夹归类并挂载'}
                      </button>
                    </div>
                  </div>

                  {/* Choice B: Enter subfolder triage */}
                  {session.summary.directories > 0 && (
                    <div
                      className={`triage-choice-card ${
                        session.summary.directories >= 3 ? 'triage-choice-recommended' : ''
                      }`}
                    >
                      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12 }}>
                        <div>
                          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                            <span style={{ fontWeight: 600, fontSize: 14 }}>进入子文件夹逐个分拣</span>
                            {session.summary.directories >= 3 && (
                              <span className="badge badge-amber" style={{ fontSize: 10.5, padding: '1px 7px' }}>
                                推荐 · 90 秒速审
                              </span>
                            )}
                          </div>
                          <div style={{ fontSize: 12, color: 'var(--ink-secondary)', marginTop: 3 }}>
                            按名称预判主题夹与旧写真，盲盒夹可展开 4 帧原片抽样，绝不盲扫垃圾与废弃素材
                          </div>
                        </div>
                        <button
                          type="button"
                          className={`btn ${session.summary.directories >= 3 ? 'btn-primary' : 'btn-soft-amber'}`}
                          onClick={enterStep2}
                          data-testid="btn-enter-subfolder-triage"
                        >
                          开始分拣
                          <ArrowRight size={14} weight="bold" />
                        </button>
                      </div>
                    </div>
                  )}
                </div>
              ) : session && trashConfirmOpen ? (
                /* ================= Secondary Safe Trash Confirmation View (In-Place) ================= */
                <div className="triage-confirm-view" data-testid="triage-trash-confirm-view">
                  <div className="modal-body" style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
                    <div>
                      <div className="font-serif" style={{ fontSize: 19, fontWeight: 600 }}>
                        二次确认：安全清理 {trashPaths.size} 项不挂载素材
                      </div>
                      <div style={{ fontSize: 12.5, color: 'var(--ink-secondary)', marginTop: 4 }}>
                        请核对以下待清理清单。清理完成后将自动应用所有分拣规则并启动增量扫描。
                      </div>
                    </div>

                    <div
                      className="triage-volume-notice"
                      data-mode={session.volume.trash_supported ? 'trash' : 'quarantine'}
                    >
                      {session.volume.trash_supported ? (
                        <>
                          <ShieldCheck size={20} weight="fill" color="var(--status-ok)" />
                          <div>
                            <div style={{ fontWeight: 600, fontSize: 13 }}>
                              移入 macOS 废纸篓（随时可放回原处）
                            </div>
                            <div style={{ fontSize: 12, color: 'var(--ink-secondary)', marginTop: 2 }}>
                              当前目录位于本机卷（{session.volume.fs_type.toUpperCase()}），所选项目将调用系统废纸篓移动，绝不永久删除。
                            </div>
                          </div>
                        </>
                      ) : (
                        <>
                          <ShieldCheck size={20} weight="fill" color="var(--accent-amber)" />
                          <div>
                            <div style={{ fontWeight: 600, fontSize: 13 }}>
                              网络共享盘安全隔离模式（零拷贝移入 _待清理回收站/）
                            </div>
                            <div style={{ fontSize: 12, color: 'var(--ink-secondary)', marginTop: 2 }}>
                              网络共享盘不支持系统废纸篓，将按原目录结构零拷贝移入同卷「_待清理回收站/」隔离目录，绝不永久删除。
                            </div>
                          </div>
                        </>
                      )}
                    </div>

                    <div className="triage-trash-list">
                      {Array.from(trashPaths).map((relPath) => {
                        const meta = entryMetaByRelPath.get(relPath);
                        const isDir = meta ? meta.entry_type === 'dir' : !/\.[a-z0-9]{2,5}$/i.test(relPath);
                        return (
                          <div key={relPath} className="triage-trash-item">
                            <div style={{ display: 'flex', alignItems: 'center', gap: 9, minWidth: 0 }}>
                              {isDir ? (
                                <Folder size={16} weight="duotone" color="var(--status-danger)" />
                              ) : (
                                <FilmStrip size={16} color="var(--status-danger)" />
                              )}
                              <span
                                className="font-mono"
                                style={{
                                  fontSize: 12.5,
                                  overflow: 'hidden',
                                  textOverflow: 'ellipsis',
                                  whiteSpace: 'nowrap',
                                }}
                              >
                                {relPath}
                              </span>
                              {meta && isDir && (
                                <span style={{ fontSize: 11.5, color: 'var(--ink-muted)', flexShrink: 0 }}>
                                  {meta.media_count}
                                  {meta.media_count_capped ? '+' : ''} 项媒体
                                </span>
                              )}
                            </div>
                            <button
                              type="button"
                              className="btn btn-ghost btn-sm"
                              onClick={() => {
                                setTrashPaths((prev) => {
                                  const next = new Set(prev);
                                  next.delete(relPath);
                                  return next;
                                });
                              }}
                            >
                              移出清单
                            </button>
                          </div>
                        );
                      })}
                    </div>
                  </div>

                  <div className="triage-footer">
                    <div style={{ fontSize: 12, color: 'var(--ink-muted)' }}>
                      在编工程引用过的素材会被后端自动拦截保护
                    </div>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                      <button
                        type="button"
                        className="btn"
                        disabled={submitting}
                        onClick={() => setTrashConfirmOpen(false)}
                      >
                        返回修改
                      </button>
                      <button
                        type="button"
                        className="btn btn-danger"
                        disabled={submitting}
                        onClick={() => void executeStep2Commit()}
                        data-testid="btn-triage-confirm-trash"
                      >
                        <Trash size={14} />
                        {submitting
                          ? '正在清理并应用…'
                          : trashPaths.size === 0
                            ? '跳过清理并应用挂载'
                            : session.volume.trash_supported
                              ? `确认移入废纸篓并挂载 (${trashPaths.size})`
                              : `确认移入隔离回收站并挂载 (${trashPaths.size})`}
                      </button>
                    </div>
                  </div>
                </div>
              ) : session ? (
                /* ================= STEP 2: Editorial Triage Gallery (1080px) ================= */
                <div className="triage-step2-wrap" data-testid="triage-step2">
                  {/* Top controls & banners */}
                  <div className="triage-step2-top">
                    {/* High-confidence suggestion banner */}
                    {(highConfThemes.length > 0 || highConfPortraits.length > 0) && (
                      <div className="triage-suggest-banner" data-testid="triage-suggest-banner">
                        <div style={{ display: 'flex', alignItems: 'center', gap: 9, fontSize: 13 }}>
                          <Sparkle size={16} weight="fill" color="var(--accent-amber)" />
                          <span>
                            已按名称识别{' '}
                            <strong className="font-mono">{highConfThemes.length}</strong> 个明确主题夹
                            {highConfPortraits.length > 0 ? (
                              <>
                                {' '}
                                与 <strong className="font-mono">{highConfPortraits.length}</strong> 个疑似旧写真
                              </>
                            ) : null}
                            <span style={{ color: 'var(--ink-muted)', marginLeft: 8, fontSize: 12 }}>
                              （疑似写真仅设为不挂载，默认不勾选移入废纸篓）
                            </span>
                          </span>
                        </div>
                        <button
                          type="button"
                          className="btn btn-primary btn-sm"
                          disabled={acceptingSuggestions}
                          onClick={() => void handleAcceptHighConfidence()}
                          data-testid="btn-accept-high-confidence"
                        >
                          <Check size={13} weight="bold" />
                          {acceptingSuggestions ? '采纳中…' : '一键采纳明确预判'}
                        </button>
                      </div>
                    )}

                    {/* Camera shell auto-expansion notice */}
                    {autoExpandedPath && (
                      <div className="triage-camera-banner" data-testid="triage-camera-banner">
                        <Camera size={15} weight="duotone" color="var(--accent-amber)" />
                        <span>
                          已自动穿透相机目录：
                          <strong className="font-mono" style={{ marginLeft: 4 }}>
                            {autoExpandedPath}
                          </strong>
                        </span>
                        {currentPath && (
                          <button
                            type="button"
                            className="btn btn-soft-amber btn-sm"
                            style={{ marginLeft: 'auto', height: 24, fontSize: 11.5 }}
                            onClick={(e) => {
                              setDomainPopover({
                                relPath: currentPath,
                                entryType: 'dir',
                                anchor: computeAnchor(e.currentTarget),
                              });
                            }}
                            data-testid="btn-classify-current-folder"
                          >
                            {currentFolderRule?.action === 'include'
                              ? `本夹已纳入：${
                                  currentFolderRule.domain_group
                                    ? domainMap.get(currentFolderRule.domain_group)?.label || '已归类'
                                    : '默认类别'
                                }`
                              : '整夹纳入本相机目录 ▾'}
                          </button>
                        )}
                      </div>
                    )}

                    {/* Subfolder context bar (when inside a non-root dir without camera banner) */}
                    {currentPath && !autoExpandedPath && (
                      <div className="triage-subbar">
                        <button
                          type="button"
                          className="btn btn-ghost btn-sm"
                          style={{ height: 24, padding: '0 8px' }}
                          onClick={() => {
                            const parent = currentPath.includes('/')
                              ? currentPath.slice(0, currentPath.lastIndexOf('/'))
                              : '';
                            navigateTo(parent);
                          }}
                        >
                          <ArrowLeft size={12} /> 返回上一级
                        </button>
                        <span style={{ fontSize: 12, color: 'var(--ink-muted)' }}>
                          当前位于 <span className="font-mono">{currentPath}</span>
                          {currentFolderMeta?.in_use_by_projects.length
                            ? ` · 已被工程「${currentFolderMeta.in_use_by_projects.join('、')}」引用`
                            : ''}
                        </span>
                        <button
                          type="button"
                          className="btn btn-sm"
                          style={{ marginLeft: 'auto', height: 24, fontSize: 11.5 }}
                          onClick={(e) => {
                            setDomainPopover({
                              relPath: currentPath,
                              entryType: 'dir',
                              anchor: computeAnchor(e.currentTarget),
                            });
                          }}
                          data-testid="btn-classify-current-folder"
                        >
                          {currentFolderRule?.action === 'include'
                            ? `整夹状态：${
                                currentFolderRule.domain_group
                                  ? domainMap.get(currentFolderRule.domain_group)?.label || '已纳入'
                                  : '已纳入'
                              }`
                            : currentFolderRule?.action === 'exclude'
                              ? '整夹状态：不挂载'
                              : '设置当前整夹类别 ▾'}
                        </button>
                      </div>
                    )}

                    {/* Filter pills + search + auto-sample toggle */}
                    <div className="triage-filter-bar">
                      <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                        {(
                          [
                            ['all', '全部', filterCounts.all],
                            ['pending', '待判断', filterCounts.pending],
                            ['portrait', '疑似写真', filterCounts.portrait],
                            ['included', '已归类', filterCounts.included],
                            ['excluded', '不挂载', filterCounts.excluded],
                          ] as Array<[FilterTab, string, number]>
                        ).map(([tabId, label, count]) => (
                          <button
                            key={tabId}
                            type="button"
                            className="triage-filter-pill"
                            data-active={filterTab === tabId}
                            data-testid={`triage-filter-${tabId}`}
                            onClick={() => setFilterTab(tabId)}
                          >
                            <span>{label}</span>
                            <span className="font-mono triage-filter-count">{count}</span>
                          </button>
                        ))}
                      </div>

                      <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                        <div style={{ position: 'relative', width: 185 }}>
                          <MagnifyingGlass
                            size={13}
                            style={{
                              position: 'absolute',
                              left: 9,
                              top: '50%',
                              transform: 'translateY(-50%)',
                              color: 'var(--ink-muted)',
                            }}
                          />
                          <input
                            className="input"
                            style={{ height: 28, paddingLeft: 28, fontSize: 12 }}
                            placeholder="筛选文件夹/文件名"
                            value={searchText}
                            onChange={(e) => setSearchText(e.target.value)}
                          />
                        </div>

                        <label className="triage-switch-label" title="在待判断列表自动展开前 6 个子夹的 4 帧代表缩略图">
                          <input
                            type="checkbox"
                            checked={autoSamplePending}
                            onChange={(e) => setAutoSamplePending(e.target.checked)}
                          />
                          <span>待判断项自动展开 4 帧抽样</span>
                        </label>
                      </div>
                    </div>

                    {/* Batch action bar when checkboxes selected */}
                    {selectedPaths.size > 0 && (
                      <div className="triage-batch-bar" data-testid="triage-batch-bar">
                        <span style={{ fontSize: 12.5, fontWeight: 500 }}>
                          已勾选 <strong className="font-mono">{selectedPaths.size}</strong> 项
                        </span>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                          <button
                            type="button"
                            className="btn btn-soft-amber btn-sm"
                            onClick={(e) => {
                              setDomainPopover({
                                relPath: '',
                                entryType: 'dir',
                                anchor: computeAnchor(e.currentTarget),
                                batch: true,
                              });
                            }}
                          >
                            统一归类 ▾
                          </button>
                          <button
                            type="button"
                            className="btn btn-sm"
                            onClick={() => applySelectedRule({ action: 'exclude', domain_group: null })}
                          >
                            统一设为不挂载
                          </button>
                          <button
                            type="button"
                            className="btn btn-danger btn-sm"
                            onClick={() => {
                              let skipped = 0;
                              setTrashPaths((prev) => {
                                const next = new Set(prev);
                                for (const rp of selectedPaths) {
                                  const meta = entryMetaByRelPath.get(rp);
                                  if (meta && meta.in_use_by_projects.length > 0) {
                                    skipped += 1;
                                    continue;
                                  }
                                  upsertRule(rp, meta?.entry_type || 'dir', {
                                    action: 'exclude',
                                    domain_group: null,
                                  });
                                  next.add(rp);
                                }
                                return next;
                              });
                              setSelectedPaths(new Set());
                              if (skipped > 0) {
                                onToast(`已跳过 ${skipped} 个被工程引用的受保护项目`);
                              }
                            }}
                          >
                            <Trash size={12} /> 加入待清理清单
                          </button>
                          <button
                            type="button"
                            className="btn btn-ghost btn-sm"
                            onClick={() => setSelectedPaths(new Set())}
                          >
                            取消选择
                          </button>
                        </div>
                      </div>
                    )}
                  </div>

                  {/* Main scrollable body */}
                  <div className="triage-scroll-body">
                    {entriesLoading ? (
                      <div style={{ padding: 48, textAlign: 'center', color: 'var(--ink-muted)' }}>
                        正在扫描当前层级…
                      </div>
                    ) : filteredEntries.length === 0 ? (
                      <div style={{ padding: 52, textAlign: 'center', color: 'var(--ink-muted)' }}>
                        <CheckCircle size={30} weight="duotone" color="var(--status-ok)" />
                        <div style={{ marginTop: 8, fontSize: 13.5 }}>
                          {filterTab === 'pending'
                            ? '当前目录已无待判断项，可切回「全部」核对或直接确认应用'
                            : '当前筛选下没有匹配项目'}
                        </div>
                      </div>
                    ) : (
                      <>
                        {/* Subdirectory rows */}
                        {filteredDirs.length > 0 && (
                          <div className="triage-dir-list">
                            {filteredDirs.map((entry) => {
                              const eff = getEffectiveRule(entry);
                              const pill = renderStatusPillLabel(entry);
                              const isSelected = selectedPaths.has(entry.rel_path);
                              const isFocused = focusedRelPath === entry.rel_path;
                              const isSampleOpen = expandedSamples.has(entry.rel_path);
                              const isSampleLoading = loadingSamples.has(entry.rel_path);
                              const samples = samplesByPath[entry.rel_path] || [];
                              const isExcluded = eff.decided && eff.action === 'exclude';
                              const isTrashMarked = trashPaths.has(entry.rel_path);
                              const isProtected = entry.in_use_by_projects.length > 0;

                              return (
                                <div
                                  key={entry.rel_path}
                                  ref={(el) => {
                                    rowRefs.current[entry.rel_path] = el;
                                  }}
                                  className="triage-dir-block"
                                  data-focused={isFocused}
                                  data-excluded={isExcluded}
                                  data-testid={`triage-row-${entry.rel_path}`}
                                  onClick={() => setFocusedRelPath(entry.rel_path)}
                                >
                                  <div className="triage-dir-row">
                                    <div className="triage-dir-left">
                                      <input
                                        type="checkbox"
                                        checked={isSelected}
                                        onClick={(e) => e.stopPropagation()}
                                        onChange={() => {
                                          setSelectedPaths((prev) => {
                                            const next = new Set(prev);
                                            if (next.has(entry.rel_path)) next.delete(entry.rel_path);
                                            else next.add(entry.rel_path);
                                            return next;
                                          });
                                        }}
                                      />
                                      <Folder
                                        size={17}
                                        weight="duotone"
                                        color={
                                          isExcluded
                                            ? 'var(--ink-muted)'
                                            : entry.confidence === 'conflict'
                                              ? 'var(--status-warn)'
                                              : 'var(--accent-amber)'
                                        }
                                        style={{ flexShrink: 0 }}
                                      />
                                      <span
                                        className="triage-dir-name"
                                        title={entry.rel_path}
                                        onDoubleClick={() => navigateTo(entry.rel_path)}
                                      >
                                        {entry.name}
                                      </span>

                                      {entry.confidence === 'conflict' && (
                                        <span
                                          className="badge badge-warn"
                                          style={{ fontSize: 10.5, padding: '1px 7px' }}
                                          title={
                                            entry.suggested_domain_label
                                              ? `同时命中「${entry.suggested_domain_label}」与写真词，需人工确认`
                                              : '混合词冲突，需人工确认'
                                          }
                                        >
                                          混合词待确认
                                        </span>
                                      )}

                                      {entry.is_container && (
                                        <span
                                          className="badge"
                                          style={{ fontSize: 10.5, padding: '1px 7px' }}
                                        >
                                          可进夹分拣
                                        </span>
                                      )}

                                      {isProtected && (
                                        <span
                                          className="badge badge-ok"
                                          style={{ fontSize: 10.5, padding: '1px 7px' }}
                                          title={`已被混剪工程引用：${entry.in_use_by_projects.join('、')}`}
                                        >
                                          <ShieldCheck size={11} /> 工程引用保护
                                        </span>
                                      )}

                                      {eff.tags.length > 0 && (
                                        <span className="badge" style={{ fontSize: 10.5, padding: '1px 6px' }}>
                                          #{eff.tags.slice(0, 2).join(' #')}
                                          {eff.tags.length > 2 ? ` +${eff.tags.length - 2}` : ''}
                                        </span>
                                      )}
                                    </div>

                                    <div className="triage-dir-right">
                                      {/* Secondary actions revealed on hover/focus */}
                                      <div className="triage-row-actions">
                                        {entry.media_count > 0 && (
                                          <button
                                            type="button"
                                            className={`btn btn-ghost btn-sm ${isSampleOpen ? 'triage-action-active' : ''}`}
                                            style={{ height: 24, padding: '0 7px', fontSize: 11.5 }}
                                            onClick={(e) => {
                                              e.stopPropagation();
                                              toggleSampleRow(entry.rel_path);
                                            }}
                                            data-testid={`btn-triage-sample-${entry.rel_path}`}
                                          >
                                            <Eye size={12} /> 抽样
                                          </button>
                                        )}
                                        <button
                                          type="button"
                                          className="btn btn-ghost btn-sm"
                                          style={{ height: 24, padding: '0 7px', fontSize: 11.5 }}
                                          onClick={(e) => {
                                            e.stopPropagation();
                                            setDomainPopover(null);
                                            setTagPopoverDraft('');
                                            setTagPopover({
                                              relPath: entry.rel_path,
                                              entryType: 'dir',
                                              anchor: computeAnchor(e.currentTarget, 240, 180),
                                            });
                                          }}
                                          data-testid={`btn-triage-tag-${entry.rel_path}`}
                                        >
                                          <Tag size={12} />
                                          {eff.tags.length > 0 ? `#${eff.tags.length}` : '标签'}
                                        </button>
                                        <button
                                          type="button"
                                          className="btn btn-ghost btn-sm"
                                          style={{ height: 24, padding: '0 7px', fontSize: 11.5 }}
                                          onClick={(e) => {
                                            e.stopPropagation();
                                            navigateTo(entry.rel_path);
                                          }}
                                          data-testid={`btn-triage-enter-${entry.rel_path}`}
                                        >
                                          进夹 ▸
                                        </button>
                                      </div>

                                      <span className="font-mono triage-media-count">
                                        {entry.media_count}
                                        {entry.media_count_capped ? '+' : ''} 项
                                      </span>

                                      {/* Trash toggle ONLY when excluded and not protected */}
                                      {isExcluded && !isProtected && (
                                        <label
                                          className="triage-trash-toggle"
                                          data-checked={isTrashMarked}
                                          onClick={(e) => e.stopPropagation()}
                                          data-testid={`toggle-triage-trash-${entry.rel_path}`}
                                        >
                                          <input
                                            type="checkbox"
                                            checked={isTrashMarked}
                                            onChange={() => toggleTrashMark(entry)}
                                          />
                                          <Trash size={12} />
                                          <span>
                                            {session.volume.trash_supported
                                              ? '顺便移入废纸篓'
                                              : '移入隔离回收站'}
                                          </span>
                                        </label>
                                      )}

                                      {/* Single clickable category/status capsule */}
                                      <button
                                        type="button"
                                        className={`triage-status-pill triage-pill-${pill.variant}`}
                                        onClick={(e) => {
                                          e.stopPropagation();
                                          setTagPopover(null);
                                          setPopoverNewDomainOpen(false);
                                          setDomainPopover({
                                            relPath: entry.rel_path,
                                            entryType: 'dir',
                                            anchor: computeAnchor(e.currentTarget, 250, 340),
                                          });
                                        }}
                                        data-testid={`triage-status-pill-${entry.rel_path}`}
                                      >
                                        <span>{pill.text}</span>
                                      </button>
                                    </div>
                                  </div>

                                  {/* 4-frame sample filmstrip */}
                                  <AnimatePresence initial={false}>
                                    {isSampleOpen && (
                                      <motion.div
                                        initial={{ opacity: 0, height: 0 }}
                                        animate={{ opacity: 1, height: 'auto' }}
                                        exit={{ opacity: 0, height: 0 }}
                                        transition={{ duration: 0.18 }}
                                        style={{ overflow: 'hidden' }}
                                        data-testid={`triage-sample-strip-${entry.rel_path}`}
                                      >
                                        <div className="triage-sample-panel">
                                          {isSampleLoading ? (
                                            <div style={{ fontSize: 12, color: 'var(--ink-muted)', padding: '14px 4px' }}>
                                              正在抽取 4 帧代表画面…
                                            </div>
                                          ) : samples.length === 0 ? (
                                            <div style={{ fontSize: 12, color: 'var(--ink-muted)', padding: '10px 4px' }}>
                                              该文件夹暂无可抽样媒体
                                            </div>
                                          ) : (
                                            <div className="triage-sample-grid">
                                              {samples.map((s) => (
                                                <button
                                                  key={s.rel_path}
                                                  type="button"
                                                  className="triage-sample-thumb"
                                                  title={`点击原片预览：${s.name}`}
                                                  onClick={(e) => {
                                                    e.stopPropagation();
                                                    setPreviewTarget({
                                                      url: apiUrl(s.stream_url),
                                                      mediaType: s.media_type,
                                                      title: s.name,
                                                      subtitle: s.rel_path,
                                                      rect: e.currentTarget.getBoundingClientRect(),
                                                    });
                                                  }}
                                                  data-testid={`triage-sample-thumb-${entry.rel_path}`}
                                                >
                                                  <img
                                                    src={apiUrl(s.thumb_url)}
                                                    alt={s.name}
                                                    loading="lazy"
                                                  />
                                                  {s.media_type === 'video' && (
                                                    <span className="triage-play-dot">
                                                      <Play size={11} weight="fill" />
                                                    </span>
                                                  )}
                                                  <span className="triage-thumb-caption">{s.name}</span>
                                                </button>
                                              ))}
                                            </div>
                                          )}

                                          {/* Quick-assign bar below filmstrip */}
                                          <div className="triage-quick-bar">
                                            <span style={{ fontSize: 11.5, color: 'var(--ink-muted)' }}>
                                              一键归类：
                                            </span>
                                            {QUICK_DOMAINS.map((domain) => (
                                              <button
                                                key={domain.label}
                                                type="button"
                                                className="btn btn-sm"
                                                style={{ height: 24, fontSize: 11.5 }}
                                                onClick={(e) => {
                                                  e.stopPropagation();
                                                  void handleQuickAssign(entry, domain);
                                                }}
                                              >
                                                {domain.label}
                                              </button>
                                            ))}
                                            <button
                                              type="button"
                                              className="btn btn-ghost btn-sm"
                                              style={{ height: 24, fontSize: 11.5, color: 'var(--status-danger)' }}
                                              onClick={(e) => {
                                                e.stopPropagation();
                                                upsertRule(entry.rel_path, entry.entry_type, { action: 'exclude', domain_group: null });
                                              }}
                                            >
                                              不挂载
                                            </button>
                                          </div>
                                        </div>
                                      </motion.div>
                                    )}
                                  </AnimatePresence>
                                </div>
                              );
                            })}
                          </div>
                        )}

                        {/* Same-window single-file 4-column card grid */}
                        {filteredFiles.length > 0 && (
                          <div style={{ marginTop: filteredDirs.length > 0 ? 18 : 0 }}>
                            {filteredDirs.length > 0 && (
                              <div className="sidebar-section-title" style={{ padding: '0 2px', marginBottom: 10 }}>
                                直属媒体文件 ({filteredFiles.length})
                              </div>
                            )}
                            <div className="triage-files-grid" data-testid="triage-files-grid">
                              {filteredFiles.map((entry) => {
                                const eff = getEffectiveRule(entry);
                                const isExcluded = eff.decided && eff.action === 'exclude';
                                const isIncluded = eff.decided && eff.action === 'include';
                                const isTrashMarked = trashPaths.has(entry.rel_path);
                                const isProtected = entry.in_use_by_projects.length > 0;
                                const isFocused = focusedRelPath === entry.rel_path;
                                const domainLabel = eff.domainGroup
                                  ? domainMap.get(eff.domainGroup)?.label || eff.domainGroup
                                  : '沿用目录类别';
                                const tagDraft = fileTagInputs[entry.rel_path] || '';

                                return (
                                  <div
                                    key={entry.rel_path}
                                    ref={(el) => {
                                      rowRefs.current[entry.rel_path] = el;
                                    }}
                                    className="triage-file-card"
                                    data-focused={isFocused}
                                    data-excluded={isExcluded}
                                    data-testid={`triage-file-card-${entry.rel_path}`}
                                    onClick={() => setFocusedRelPath(entry.rel_path)}
                                  >
                                    <button
                                      type="button"
                                      className="triage-file-thumb"
                                      title="点击原片流播预览"
                                      onClick={(e) => {
                                        e.stopPropagation();
                                        setPreviewTarget({
                                          url: triageStreamUrl(session.session_id, entry.rel_path),
                                          mediaType: entry.media_type === 'image' ? 'image' : 'video',
                                          title: entry.name,
                                          subtitle: entry.rel_path,
                                          rect: e.currentTarget.getBoundingClientRect(),
                                        });
                                      }}
                                    >
                                      <img
                                        src={triageThumbUrl(session.session_id, entry.rel_path)}
                                        alt={entry.name}
                                        loading="lazy"
                                      />
                                      <span className="triage-file-kind-pill">
                                        {entry.media_type === 'video' ? (
                                          <>
                                            <Play size={10} weight="fill" /> 视频
                                          </>
                                        ) : (
                                          <>
                                            <ImageIcon size={10} /> 图片
                                          </>
                                        )}
                                      </span>
                                      {isProtected && (
                                        <span className="triage-file-protect-pill">
                                          <ShieldCheck size={10} /> 已引用
                                        </span>
                                      )}
                                    </button>

                                    <div className="triage-file-body">
                                      <div className="triage-file-name" title={entry.name}>
                                        {entry.name}
                                      </div>

                                      {/* Keep / Exclude / Trash segmented switch */}
                                      <div className="triage-file-seg">
                                        <button
                                          type="button"
                                          className="triage-seg-btn"
                                          data-active={isIncluded || !eff.decided}
                                          onClick={(e) => {
                                            e.stopPropagation();
                                            upsertRule(entry.rel_path, 'file', { action: 'include' });
                                          }}
                                        >
                                          保留
                                        </button>
                                        <button
                                          type="button"
                                          className="triage-seg-btn"
                                          data-active={isExcluded && !isTrashMarked}
                                          onClick={(e) => {
                                            e.stopPropagation();
                                            upsertRule(entry.rel_path, 'file', {
                                              action: 'exclude',
                                              domain_group: null,
                                            });
                                            setTrashPaths((prev) => {
                                              if (!prev.has(entry.rel_path)) return prev;
                                              const next = new Set(prev);
                                              next.delete(entry.rel_path);
                                              return next;
                                            });
                                          }}
                                        >
                                          不挂载
                                        </button>
                                        {!isProtected && (
                                          <button
                                            type="button"
                                            className="triage-seg-btn triage-seg-danger"
                                            data-active={isTrashMarked}
                                            onClick={(e) => {
                                              e.stopPropagation();
                                              upsertRule(entry.rel_path, 'file', {
                                                action: 'exclude',
                                                domain_group: null,
                                              });
                                              setTrashPaths((prev) => {
                                                const next = new Set(prev);
                                                if (next.has(entry.rel_path)) next.delete(entry.rel_path);
                                                else next.add(entry.rel_path);
                                                return next;
                                              });
                                              setIsDirty(true);
                                            }}
                                          >
                                            🗑 待清理
                                          </button>
                                        )}
                                      </div>

                                      {/* File category selector pill */}
                                      <button
                                        type="button"
                                        className="triage-file-domain-btn"
                                        onClick={(e) => {
                                          e.stopPropagation();
                                          setTagPopover(null);
                                          setPopoverNewDomainOpen(false);
                                          setDomainPopover({
                                            relPath: entry.rel_path,
                                            entryType: 'file',
                                            anchor: computeAnchor(e.currentTarget, 240, 320),
                                          });
                                        }}
                                      >
                                        <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                                          类别：{domainLabel}
                                        </span>
                                        <CaretRight size={11} />
                                      </button>

                                      {/* Inline manual #tags */}
                                      <div className="triage-file-tags">
                                        {eff.tags.map((tag) => (
                                          <span key={tag} className="tag-chip" style={{ fontSize: 10.5, padding: '1px 6px' }}>
                                            #{tag}
                                            <button
                                              type="button"
                                              aria-label={`移除标签 ${tag}`}
                                              style={{
                                                border: 'none',
                                                background: 'transparent',
                                                padding: 0,
                                                marginLeft: 2,
                                                display: 'inline-flex',
                                                color: 'var(--ink-muted)',
                                              }}
                                              onClick={(e) => {
                                                e.stopPropagation();
                                                upsertRule(entry.rel_path, 'file', {
                                                  action: eff.decided ? eff.action : 'include',
                                                  tags: eff.tags.filter((t) => t !== tag),
                                                });
                                              }}
                                            >
                                              <X size={9} />
                                            </button>
                                          </span>
                                        ))}
                                        <input
                                          className="triage-inline-tag-input"
                                          placeholder="+ #人工标签 回车"
                                          value={tagDraft}
                                          data-testid={`input-file-tag-${entry.rel_path}`}
                                          onClick={(e) => e.stopPropagation()}
                                          onChange={(e) =>
                                            setFileTagInputs((prev) => ({
                                              ...prev,
                                              [entry.rel_path]: e.target.value,
                                            }))
                                          }
                                          onKeyDown={(e) => {
                                            if (e.key === 'Enter' && tagDraft.trim()) {
                                              e.preventDefault();
                                              const added = parseTagText(tagDraft);
                                              const merged = Array.from(new Set([...eff.tags, ...added]));
                                              upsertRule(entry.rel_path, 'file', {
                                                action: eff.action === 'exclude' ? 'exclude' : 'include',
                                                tags: merged,
                                              });
                                              setFileTagInputs((prev) => ({
                                                ...prev,
                                                [entry.rel_path]: '',
                                              }));
                                            }
                                          }}
                                        />
                                      </div>
                                    </div>
                                  </div>
                                );
                              })}
                            </div>
                          </div>
                        )}
                      </>
                    )}
                  </div>

                  {/* Fixed bottom summary bar */}
                  <div className="triage-footer" data-testid="triage-footer">
                    <div style={{ display: 'flex', alignItems: 'center', gap: 14, flexWrap: 'wrap', minWidth: 0 }}>
                      <div style={{ fontSize: 12.5, color: 'var(--ink-secondary)' }}>
                        将挂载 <strong className="font-mono" style={{ color: 'var(--ink-primary)' }}>{bottomSummary.includeDirs}</strong> 夹 · 暂缓{' '}
                        <strong className="font-mono">{bottomSummary.pendingDirs}</strong> 夹(本次不扫) · 不挂载{' '}
                        <strong className="font-mono">{bottomSummary.excludeDirs}</strong> 夹
                        {bottomSummary.fileRulesCount > 0 ? (
                          <span>
                            {' '}
                            · 单文件规则 <strong className="font-mono">{bottomSummary.fileRulesCount}</strong> 条
                          </span>
                        ) : null}
                      </div>

                      {trashPaths.size > 0 && (
                        <span
                          className="badge"
                          style={{
                            background: 'var(--status-danger-soft)',
                            color: 'var(--status-danger)',
                            borderColor: 'rgba(192, 57, 43, 0.25)',
                          }}
                          data-testid="triage-trash-count-pill"
                        >
                          <Trash size={12} /> 含 {trashPaths.size} 项待清理
                        </span>
                      )}

                      <label
                        style={{
                          display: 'inline-flex',
                          alignItems: 'center',
                          gap: 6,
                          fontSize: 12,
                          color: 'var(--ink-secondary)',
                          cursor: 'pointer',
                        }}
                      >
                        <input
                          type="checkbox"
                          checked={unmatchedPolicy === 'pending'}
                          onChange={(e) => {
                            setUnmatchedPolicy(e.target.checked ? 'pending' : 'include');
                            setIsDirty(true);
                          }}
                          data-testid="checkbox-unmatched-pending"
                        />
                        <span>新增陌生子夹先待审不盲扫</span>
                      </label>
                    </div>

                    <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexShrink: 0 }}>
                      <span className="triage-kbd-hint">
                        <span className="kbd">↑↓</span> 移动 · <span className="kbd">Space</span> 抽样 ·{' '}
                        <span className="kbd">X</span> 排除 · <span className="kbd">Enter</span> 进夹
                      </span>
                      <button type="button" className="btn btn-sm" onClick={requestClose}>
                        取消
                      </button>
                      <button
                        type="button"
                        className="btn btn-primary"
                        disabled={submitting}
                        onClick={handleStep2SubmitClick}
                        data-testid="btn-triage-commit"
                      >
                        {submitting ? '正在应用…' : trashPaths.size > 0 ? '下一步：核对清理单' : '确认并应用'}
                      </button>
                    </div>
                  </div>
                </div>
              ) : null}
            </motion.div>

            {/* Anchored lightweight Category/Status Popover */}
            {domainPopover && (
              <div
                className="triage-popover"
                data-triage-popover="true"
                data-testid="triage-domain-popover"
                style={{
                  top: domainPopover.anchor.top,
                  left: domainPopover.anchor.left,
                  transform: domainPopover.anchor.openUp ? 'translateY(-100%)' : undefined,
                }}
              >
                <div className="triage-popover-title">选择归属大类或状态</div>
                <div className="triage-popover-list">
                  {localDomains.map((d) => (
                    <button
                      key={d.id}
                      type="button"
                      className="triage-popover-item"
                      onClick={() => applyPopoverRule({ action: 'include', domain_group: d.id })}
                    >
                      <span>{d.label}</span>
                      {d.builtin === false && (
                        <span style={{ fontSize: 10.5, color: 'var(--accent-amber)' }}>自定义</span>
                      )}
                    </button>
                  ))}
                </div>

                {/* Inline + New Domain inside popover */}
                <div className="triage-popover-divider" />
                {popoverNewDomainOpen ? (
                  <div style={{ display: 'flex', gap: 6, padding: '4px 6px' }}>
                    <input
                      autoFocus
                      className="input"
                      style={{ height: 26, fontSize: 12, padding: '2px 7px' }}
                      placeholder="输入新大类名称"
                      value={popoverNewDomainName}
                      onChange={(e) => setPopoverNewDomainName(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter') {
                          e.preventDefault();
                          void handleCreatePopoverDomain();
                        }
                      }}
                    />
                    <button
                      type="button"
                      className="btn btn-soft-amber btn-sm"
                      style={{ height: 26, padding: '0 8px' }}
                      disabled={creatingDomain || !popoverNewDomainName.trim()}
                      onClick={() => void handleCreatePopoverDomain()}
                    >
                      建类
                    </button>
                  </div>
                ) : (
                  <button
                    type="button"
                    className="triage-popover-item"
                    style={{ color: 'var(--accent-amber-strong)' }}
                    onClick={() => setPopoverNewDomainOpen(true)}
                  >
                    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
                      <Plus size={12} /> 新建类别
                    </span>
                  </button>
                )}

                {!domainPopover.batch && (
                  <>
                    <div className="triage-popover-divider" />
                    <button
                      type="button"
                      className="triage-popover-item"
                      onClick={() => applyPopoverRule({ action: 'pending', domain_group: null })}
                    >
                      暂缓待判（本次不扫）
                    </button>
                    <button
                      type="button"
                      className="triage-popover-item"
                      style={{ color: 'var(--status-danger)' }}
                      onClick={() => applyPopoverRule({ action: 'exclude', domain_group: null })}
                    >
                      设为不挂载
                    </button>
                  </>
                )}
              </div>
            )}

            {/* Anchored lightweight Folder Tag Popover */}
            {tagPopover && (
              <div
                className="triage-popover"
                data-triage-popover="true"
                style={{
                  top: tagPopover.anchor.top,
                  left: tagPopover.anchor.left,
                  transform: tagPopover.anchor.openUp ? 'translateY(-100%)' : undefined,
                  width: 248,
                }}
              >
                <div className="triage-popover-title">为文件夹预设人工标签</div>
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 5, padding: '4px 6px 8px' }}>
                  {(draftRules[tagPopover.relPath]?.tags || []).length === 0 ? (
                    <span style={{ fontSize: 11.5, color: 'var(--ink-muted)' }}>暂无标签，下方输入回车添加</span>
                  ) : (
                    (draftRules[tagPopover.relPath]?.tags || []).map((tag) => (
                      <span key={tag} className="tag-chip" style={{ fontSize: 11 }}>
                        #{tag}
                        <button
                          type="button"
                          style={{
                            border: 'none',
                            background: 'transparent',
                            padding: 0,
                            marginLeft: 2,
                            display: 'inline-flex',
                            color: 'var(--ink-muted)',
                          }}
                          onClick={() => {
                            const cur = draftRules[tagPopover.relPath]?.tags || [];
                            upsertRule(tagPopover.relPath, tagPopover.entryType, {
                              tags: cur.filter((t) => t !== tag),
                            });
                          }}
                        >
                          <X size={10} />
                        </button>
                      </span>
                    ))
                  )}
                </div>
                <div style={{ display: 'flex', gap: 6, padding: '0 6px 4px' }}>
                  <input
                    autoFocus
                    className="input"
                    style={{ height: 26, fontSize: 12, padding: '2px 8px' }}
                    placeholder="输入标签回车添加"
                    value={tagPopoverDraft}
                    onChange={(e) => setTagPopoverDraft(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' && tagPopoverDraft.trim()) {
                        e.preventDefault();
                        addPopoverTags();
                      }
                    }}
                  />
                  <button
                    type="button"
                    className="btn btn-soft-amber btn-sm"
                    style={{ height: 26, padding: '0 8px' }}
                    onClick={addPopoverTags}
                  >
                    添加
                  </button>
                </div>
              </div>
            )}
          </motion.div>
        )}
      </AnimatePresence>

      {/* Direct stream QuickLook modal for pre-mount sample & single-file playback */}
      <QuickLookModal
        directMediaUrl={previewTarget?.url ?? null}
        mediaType={previewTarget?.mediaType ?? 'video'}
        title={previewTarget?.title}
        subtitle={previewTarget?.subtitle}
        originRect={previewTarget?.rect ?? null}
        onClose={() => setPreviewTarget(null)}
      />
    </>
  );
}

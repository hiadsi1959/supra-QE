/* ===========================================================================
 *  supra_timing.js — Estimation grossière des durées QE (matériau, grilles, PC)
 *  Heuristique : ordre de grandeur pour planifier, pas une garantie.
 * ========================================================================= */
(function (global) {
    'use strict';

    /** Référence calibrée (labo ~8 cœurs physiques, ~32 Go). */
    const REF_CPU = 8;

    function kProd(k) {
        return Math.max(1, (k[0] || 1) * (k[1] || 1) * (k[2] || 1));
    }

    /** Score machine hôte (API /health) — pas le navigateur. */
    function hostComputeScore(ctx) {
        const phys = Math.max(1, ctx.cpuPhysical || ctx.cpuLogical || REF_CPU);
        let score = phys / REF_CPU;
        const mem = ctx.memGb;
        if (mem != null && Number.isFinite(mem)) {
            if (mem >= 128) score *= 1.18;
            else if (mem >= 64) score *= 1.1;
            else if (mem >= 32) score *= 1.0;
            else if (mem < 16) score *= 0.72;
            else score *= 0.88;
        }
        if (ctx.mpirun) score *= 1.06;
        return Math.max(0.45, Math.min(score, 3.5));
    }

    /** Ram insuffisante pour grilles lourdes → temps × (swap / réduction effective). */
    function memoryPressureFactor(ctx, type) {
        const mem = ctx.memGb;
        if (mem == null || !Number.isFinite(mem)) return 1;
        const nat = Math.max(1, ctx.nat || 1);
        const heavy = type === 'ph' || type === 'epw' || type === 'nscf';
        if (!heavy) return 1;
        const k = type === 'nscf'
            ? kProd(ctx.kNscf || [24, 24, 24])
            : type === 'epw'
                ? kProd(ctx.kNscfEpw || [8, 8, 8])
                : kProd(ctx.kScf || [12, 12, 12]);
        const needGb = nat * Math.pow(k / 4096, 0.55) * (type === 'ph' ? 2.2 : 1.4);
        if (mem < needGb * 0.55) {
            return 1.25 + Math.min(1.8, (needGb - mem) / Math.max(mem, 8));
        }
        return 1;
    }

    function parallelScale(ctx) {
        const np = Math.max(1, ctx.nprocs || 1);
        const nt = Math.max(1, ctx.nthreads || 1);
        const phys = Math.max(1, ctx.cpuPhysical || ctx.cpuLogical || REF_CPU);
        const hostScore = hostComputeScore(ctx);
        const mpiCap = Math.min(np, phys);
        const mpi = Math.pow(mpiCap, 0.72) * Math.min(nt, 4) * 0.9;
        return Math.max(0.35, mpi * hostScore);
    }

    function natScale(nat) {
        const n = Math.max(1, nat || 1);
        return Math.pow(n / 2, 1.4);
    }

    function ecutScale(ecut) {
        const e = Math.max(30, ecut || 60);
        return Math.pow(e / 60, 1.35);
    }

    /** Nombre de q irréductibles (ldisp) — calibré Nb 4×4×4 → 13, pas 64. */
    function phIrreducibleQCount(ctx) {
        if (ctx?.phNQPoints != null && ctx.phNQPoints > 0) {
            return Math.max(1, Number(ctx.phNQPoints));
        }
        const qT = kProd(ctx?.qPh || [4, 4, 4]);
        return Math.max(1, Math.round(Math.pow(qT, 0.67) * 0.82));
    }

    /** Segment actif du journal (dernière reprise / dernier démarrage PHONON). */
    function phOutActiveSegment(text) {
        let idx = 0;
        const content = String(text || '');
        const reResume = /===== Supra-QE reprise[^\n]*=====/g;
        let m;
        while ((m = reResume.exec(content)) !== null) idx = m.index;
        const reStart = /Program PHONON v\.[\d.]+ starts on/g;
        while ((m = reStart.exec(content)) !== null) {
            if (m.index >= idx) idx = m.index;
        }
        return content.slice(idx);
    }

    /**
     * Dernière ligne « N / nqs q-points … from A to B » du segment actif.
     * last_q (B) < nqs → cette tranche JOB DONE n'est pas la grille entière.
     */
    function phQRangeFromOut(text) {
        const seg = phOutActiveSegment(text);
        const re = /(\d+)\s*\/\s*(\d+)\s+q-points[\s\S]{0,200}?from\s+(\d+)\s+to\s+(\d+)/gi;
        let last = null;
        let m;
        while ((m = re.exec(seg)) !== null) {
            last = {
                nInRun: parseInt(m[1], 10),
                nQTotal: parseInt(m[2], 10),
                startQ: parseInt(m[3], 10),
                lastQ: parseInt(m[4], 10),
            };
        }
        return last;
    }

    function phSliceIncompleteFromOut(text) {
        const r = phQRangeFromOut(text);
        return !!(r && r.nQTotal > 1 && r.lastQ < r.nQTotal);
    }

    function parseQeWallSeconds(line) {
        const s = String(line || '');
        const dm = s.match(/(\d+)d\s*(\d+)h\s*(\d+)m\s+WALL\b/);
        if (dm) {
            return (+dm[1]) * 86400 + (+dm[2]) * 3600 + (+dm[3]) * 60;
        }
        const hm = s.match(/(\d+)h\s*(\d+)m\s+WALL\b/);
        if (hm) return (+hm[1]) * 3600 + (+hm[2]) * 60;
        const sm = s.match(/([\d.]+)s\s+WALL\b/);
        if (sm) return parseFloat(sm[1]);
        return null;
    }

    function parsePhStatusRunXml(xml) {
        if (!xml) return null;
        const q = String(xml).match(/<CURRENT_Q>\s*(\d+)/i);
        if (!q) return null;
        const stopped = String(xml).match(/<STOPPED_IN>\s*([^<]+)/i);
        return {
            currentQ: parseInt(q[1], 10),
            stoppedIn: stopped ? stopped[1].trim() : '',
        };
    }

    /** Fraction intra-q quand le journal NSCF est silencieux (status_run.xml). */
    function phWithinQFromStoppedIn(stoppedIn) {
        const s = String(stoppedIn || '').toLowerCase();
        if (!s) return 0.15;
        if (/init|nscf|compute_bands|read_|wfc|setup|smallgq/i.test(s)) return 0.18;
        if (/c_bands|diag|hs_psi|h_psi/i.test(s)) return 0.42;
        if (/mix|dav|scf_ph|dr2|ortho/i.test(s)) return 0.58;
        if (/dyn|elph|frc|dvscf/i.test(s)) return 0.72;
        return 0.35;
    }

    /** Dernier cumul WALL de la section PHONON (toutes reprises comprises). */
    function phCumulativeWallSec(text) {
        let best = 0;
        const re = /PHONON\s*:[^\n]*/gi;
        let m;
        while ((m = re.exec(text || '')) !== null) {
            const w = parseQeWallSeconds(m[0]);
            if (w != null && w > best) best = w;
        }
        return best;
    }

    /**
     * @param {string} type  scf | nscf | ph | q2r | matdyn | epw | …
     * @param {string} wf    classic | epw
     * @param {object} ctx   buildTimingContext() depuis supra_app
     * @returns {{ seconds: number, detail: string }}
     */
    function estimateStep(type, wf, ctx) {
        const scale = parallelScale(ctx);
        const nat = natScale(ctx.nat);
        const ecut = ecutScale(ctx.ecutwfc);
        const kScf = kProd(ctx.kScf || [12, 12, 12]);
        const kNscf = kProd(ctx.kNscf || [24, 24, 24]);
        const kEpw = kProd(ctx.kNscfEpw || [8, 8, 8]);
        const qT = kProd(ctx.qPh || [4, 4, 4]);

        let sec = 600;
        let detail = '';

        switch (type) {
            case 'scf':
                sec = 420 * nat * (kScf / 1728) * ecut / scale;
                detail = `SCF · k³=${kScf} · nat=${ctx.nat || 1}`;
                break;
            case 'nscf':
                sec = 3600 * nat * (kNscf / 13824) * ecut / scale;
                detail = `NSCF dense · k³=${kNscf}`;
                break;
            case 'ph': {
                const qIrr = phIrreducibleQCount(ctx);
                // Calibré ~24 h wall pour Nb (13 q irréductibles, k_nscf~24³) sur ~8 cœurs, 1 MPI
                sec = 86400 * nat * nat * (qIrr / 13) * Math.sqrt(kNscf / 13824) * ecut / scale;
                detail = `ph.x · grille ${ctx.qPh?.join('×') || '?'} (~${qIrr} q irr.) · k_NSCF³=${kNscf}`;
                break;
            }
            case 'q2r':
                sec = 90 * (phIrreducibleQCount(ctx) / 13) / scale;
                detail = 'q2r.x · post-traitement rapide';
                break;
            case 'matdyn':
                sec = 240 * (phIrreducibleQCount(ctx) / 13) / scale;
                detail = 'matdyn.x · DOS / α²F';
                break;
            case 'alpha2f':
                sec = 300;
                detail = 'alpha2f.x';
                break;
            case 'epw':
                sec = 28800 * nat * (kEpw / 512) * (qT / 64) / scale;
                detail = `epw.x · Wannier + Éliashberg · k³=${kEpw}`;
                break;
            case 'pw_forces':
                sec = 7200 * nat * ecut / scale;
                detail = 'pw.x forces (SSCHA)';
                break;
            case 'sscha':
                sec = 3600;
                detail = 'SSCHA';
                break;
            default:
                sec = 1200;
                detail = type;
        }

        if (wf === 'epw' && type === 'ph') {
            sec *= 0.85;
        }

        sec *= memoryPressureFactor(ctx, type);

        sec = Math.max(30, Math.min(sec, 86400 * 14));
        const host = ctx.hostname ? `${ctx.hostname}` : 'PC calcul';
        const mpi = `${ctx.nprocs || 1}×${ctx.nthreads || 1}`;
        detail += ` · ${host} · MPI ${mpi}`;
        if (ctx.memGb != null) detail += ` · ${ctx.memGb} Go`;
        return { seconds: sec, detail };
    }

    function estimateWorkflow(wf, stepTypes, ctx) {
        let total = 0;
        const lines = [];
        (stepTypes || []).forEach(t => {
            const e = estimateStep(t, wf, ctx);
            total += e.seconds;
            lines.push({ type: t, ...e });
        });
        return { totalSeconds: total, steps: lines };
    }

    /**
     * Plan restant : saute les étapes déjà terminées (y compris communes reprises de l'autre voie).
     * @param {object} chain  APP.chain après inspectChain
     */
    function estimateWorkflowRemaining(wf, stepCalcs, ctx, chain, opts = {}) {
        const clock = opts.clock || null;
        let remainingSec = 0;
        const steps = [];
        (stepCalcs || []).forEach(c => {
            const type = typeof c === 'string' ? c : c.type;
            const st = chain?.steps?.[type];
            const done = !!(st?.done);
            const e = estimateStep(type, wf, ctx);
            let seconds = e.seconds;
            // Étape en cours : compter ce qu'il reste, pas le plan complet
            // (sinon un ph.x à mi-parcours est recompté en entier).
            if (!done && clock && clock.type === type) {
                const live = remainingSeconds(clock);
                if (live && Number.isFinite(live.remaining)) seconds = live.remaining;
            }
            if (!done) remainingSec += seconds;
            steps.push({ type, done, shared: !!st?.shared, ...e, seconds });
        });
        return { remainingSec, steps };
    }

    function formatDuration(sec, opts = {}) {
        if (sec == null || !Number.isFinite(sec)) return '—';
        sec = Math.max(0, Math.round(sec));
        if (sec < 90 && !opts.live) return `${sec} s`;
        const d = Math.floor(sec / 86400);
        let rest = sec - d * 86400;
        const h = Math.floor(rest / 3600);
        rest -= h * 3600;
        const m = Math.floor(rest / 60);
        const s = rest % 60;
        if (opts.live) {
            if (d > 0) {
                return s > 0 || opts.showSeconds
                    ? `${d} j ${h} h ${m} min ${s} s`
                    : `${d} j ${h} h ${m} min`;
            }
            if (h > 0) {
                return opts.showSeconds && m < 30
                    ? `${h} h ${m} min ${s} s`
                    : (m > 0 ? `${h} h ${m} min` : `${h} h`);
            }
            if (m > 0) return opts.showSeconds ? `${m} min ${s} s` : `${m} min`;
            return `${s} s`;
        }
        if (sec < 90) return `${sec} s`;
        if (h >= 48 && !opts.precise && d === 0) return `~${Math.round(h / 24)} j`;
        if (d > 0) return m > 0 ? `${d} j ${h} h ${m} min` : `${d} j ${h} h`;
        if (h > 0) return m > 0 ? `${h} h ${m} min` : `${h} h`;
        return `${m} min`;
    }

    /**
     * Reste affiché : décompte 1 s même quand l'estimation brute est plafonnée
     * (journal ph.x / epw.x silencieux).
     */
    function displayRemainingSeconds(clock, raw) {
        if (!clock || !raw) return null;
        if (raw.remainderUnpredictable) {
            clock._remDisp = null;
            clock._remDispAt = null;
            return null;
        }
        const rem = Math.max(0, raw.remaining);
        const progress = raw.progress ?? 0;
        const now = Date.now();
        const progBump = progress > (clock._remProg ?? 0) + 0.004;
        const rawDrop = clock._remDisp != null && rem < clock._remDisp - 30;
        if (clock._remDisp == null || clock._remDispAt == null || progBump || rawDrop) {
            clock._remDisp = rem;
            clock._remDispAt = now;
            clock._remProg = progress;
            return rem;
        }
        const tick = Math.max(0, clock._remDisp - (now - clock._remDispAt) / 1000);
        if (rem < tick - 120) {
            clock._remDisp = rem;
            clock._remDispAt = now;
            clock._remProg = progress;
            return rem;
        }
        return tick;
    }

    function formatDurationRange(sec) {
        const lo = sec * 0.55;
        const hi = sec * 1.8;
        return `${formatDuration(lo)} – ${formatDuration(hi)}`;
    }

    const QE_MONTH = {
        Jan: 0, Feb: 1, Mar: 2, Apr: 3, May: 4, Jun: 5,
        Jul: 6, Aug: 7, Sep: 8, Oct: 9, Nov: 10, Dec: 11,
    };

    function _parseQeStartMatch(m) {
        const monKey = m[2].charAt(0).toUpperCase() + m[2].slice(1, 3).toLowerCase();
        const mon = QE_MONTH[monKey];
        if (mon == null) return null;
        const day = parseInt(m[1], 10);
        const year = parseInt(m[3], 10);
        const h = parseInt(m[4], 10);
        const mi = parseInt(m[5], 10);
        const s = parseInt(m[6], 10);
        const t = new Date(year, mon, day, h, mi, s).getTime();
        return Number.isFinite(t) ? t : null;
    }

    /** Dernier « Program … starts on » (relance récente dans le .out). */
    function startedAtMsFromOutText(text) {
        if (!text) return null;
        const re = /starts on\s+(\d{1,2})([A-Za-z]{3})(\d{4})\s+at\s+(\d{1,2}):(\d{2}):(\d{2})/gi;
        let last = null;
        let m;
        while ((m = re.exec(text)) !== null) {
            const t = _parseQeStartMatch(m);
            if (t != null) last = t;
        }
        return last;
    }

    /**
     * Temps de calcul réellement accumulé par ph.x, toutes reprises comprises.
     *
     * Avec `recover=.true.` QE restaure son horloge : « total cpu time » et le
     * résumé PHONON continuent de croître d'une reprise à l'autre. C'est cette
     * durée — et non le temps écoulé depuis le tout premier lancement — qui
     * mesure l'avancement (le calcul peut dormir des semaines entre deux
     * reprises).
     */
    function phAccumulatedComputeSec(text) {
        let best = phCumulativeWallSec(text);
        const re = /total cpu time\s*:?\s*([\d.]+)\s*secs/gi;
        let m;
        while ((m = re.exec(text || '')) !== null) {
            const v = parseFloat(m[1]);
            if (Number.isFinite(v) && v > best) best = v;
        }
        return best;
    }

    /**
     * Début « effectif » du chrono ph.x : maintenant moins le temps déjà
     * calculé. `lastWriteMs` (mtime du .out) rattrape la période pendant
     * laquelle le journal reste silencieux, plafonnée pour éviter qu'une
     * sortie abandonnée ne gonfle indéfiniment le compteur.
     */
    function phEffectiveStartMs(text, opts = {}) {
        const acc = phAccumulatedComputeSec(text);
        if (!acc) return null;
        const now = opts.nowMs || Date.now();
        let wait = 0;
        if (opts.lastWriteMs) {
            wait = Math.max(0, (now - opts.lastWriteMs) / 1000);
            wait = Math.min(wait, opts.maxWaitSec == null ? 6 * 3600 : opts.maxWaitSec);
        }
        return now - (acc + wait) * 1000;
    }

    /**
     * Origine du chrono pour une étape, à partir de son .out.
     *
     * ph.x : temps cumulé (reprises). Autres programmes : début du dernier
     * lancement si le journal a été repris, sinon le premier démarrage imprimé.
     */
    function clockStartMsFromOutText(type, text, opts = {}) {
        if (!text) return null;
        if (type === 'ph') {
            const eff = phEffectiveStartMs(text, opts);
            if (eff != null) return eff;
            return startedAtMsFromOutText(phOutActiveSegment(text));
        }
        const resumed = /===== Supra-QE reprise/.test(text)
            || (text.match(/starts on\s+\d/gi) || []).length > 1;
        return resumed
            ? startedAtMsFromOutText(text)
            : earliestStartedAtMsFromOutText(text);
    }

    /** Premier démarrage imprimé (journal append / reprise). */
    function earliestStartedAtMsFromOutText(text) {
        if (!text) return null;
        const re = /starts on\s+(\d{1,2})([A-Za-z]{3})(\d{4})\s+at\s+(\d{1,2}):(\d{2}):(\d{2})/gi;
        let first = null;
        let m;
        while ((m = re.exec(text)) !== null) {
            const t = _parseQeStartMatch(m);
            if (t != null && (first == null || t < first)) first = t;
        }
        return first;
    }

    /**
     * Étapes EPW 6.1 (ordre du journal). Marqueurs du plus avancé au plus
     * tôt : un kgmap resté plus haut dans le fichier ne doit pas masquer λ.
     */
    function epwProgressFromOut(seg) {
        const text = String(seg || '');
        if (/JOB DONE/i.test(text) || /Total program execution/i.test(text)) {
            return { fraction: 1, detail: 'terminé' };
        }
        const stages = [
            [/Solve isotropic Eliashberg equations on imaginary-axis/i, 0.90, 'Éliashberg imag.'],
            [/Electron-phonon coupling strength/i, 0.78, 'λ'],
            [/Solve isotropic Eliashberg/i, 0.72, 'Éliashberg'],
            [/Finish writing \.ephmat/i, 0.62, 'ephmat'],
            [/Finish mapping k/i, 0.58, 'maillage k+q'],
            [/Using uniform q-mesh/i, 0.55, 'interpolation'],
            [/Bloch2wan/i, 0.50, 'Bloch→Wannier'],
            [/irreducible q point #/i, 0.45, 'q irr.'],
            [/Calculating kgmap|Progress kgmap/i, 0.40, 'kgmap'],
            [/Wannier Function centers|Running Wannier90/i, 0.32, 'Wannier'],
            [/Wannierization on|Initializing Wannier90/i, 0.22, 'Wannierisation'],
            [/Program\s+EPW/i, 0.06, 'démarrage'],
        ];
        for (let i = 0; i < stages.length; i++) {
            const re = stages[i][0];
            const frac = stages[i][1];
            const detail = stages[i][2];
            if (!re.test(text)) continue;
            if (detail === 'q irr.') {
                const all = text.match(/irreducible q point #\s+(\d+)/gi) || [];
                const last = all.length
                    ? all[all.length - 1].match(/(\d+)\s*$/)
                    : null;
                const n = last ? parseInt(last[1], 10) : 0;
                return {
                    fraction: Math.min(0.52, 0.42 + Math.min(Math.max(n, 1), 10) * 0.008),
                    detail: n ? `q irr. ${n}` : 'q irr.',
                };
            }
            return { fraction: frac, detail };
        }
        return { fraction: 0.06, detail: 'epw.x' };
    }

    /** Progression lue dans une sortie .out (sans appeler le serveur). */
    function qeOutActiveSegment(text) {
        let idx = 0;
        const content = String(text || '');
        const reResume = /===== Supra-QE reprise[^\n]*=====/g;
        let m;
        while ((m = reResume.exec(content)) !== null) idx = m.index;
        const reStart = /Program\s+(?:PHONON|PWSCF|EPW|Q2R|MATDYN|DYNMAT|PROJWFC|FS|BANDS|PP)\b[^\n]*starts on/gi;
        while ((m = reStart.exec(content)) !== null) {
            if (m.index >= idx) idx = m.index;
        }
        return content.slice(idx);
    }

    function progressFromOutText(type, text, ctx) {
        if (!text) return { fraction: 0.02, detail: '' };
        const activeSeg = (type !== 'ph') ? qeOutActiveSegment(text) : '';
        if (type !== 'ph' && /JOB DONE/i.test(activeSeg)) {
            return { fraction: 1, detail: 'terminé' };
        }
        if (type === 'epw' && /Total program execution/i.test(activeSeg)) {
            return { fraction: 1, detail: 'terminé' };
        }

        if (type === 'ph') {
            const seg = phOutActiveSegment(text);
            const tail = seg.length > 350000 ? seg.slice(-350000) : seg;
            const jobDoneSeg = /JOB DONE/i.test(seg);

            const qRange = phQRangeFromOut(text);
            let nQTotal = phIrreducibleQCount(ctx);
            let qBase = 0;
            let lastQRun = null;
            if (qRange) {
                nQTotal = Math.max(1, qRange.nQTotal);
                qBase = Math.max(0, qRange.startQ - 1);
                lastQRun = qRange.lastQ;
            } else {
                const qPtsM = tail.match(/\(\s*(\d+)\s+q-points\)/i)
                    || text.match(/\(\s*(\d+)\s+q-points\)/i);
                if (qPtsM) nQTotal = Math.max(1, parseInt(qPtsM[1], 10));
                const nqXml = text.match(/<NUMBER_OF_Q_POINTS>\s*(\d+)/i);
                if (nqXml) nQTotal = Math.max(nQTotal, parseInt(nqXml[1], 10));
            }

            const qMarks = tail.match(/Calculation of q\s*=/gi) || [];
            const nQInRun = qMarks.length;
            let qIndex = qBase + Math.max(0, nQInRun - 1);

            let lastIter = 0;
            const iterOnCpu = tail.match(/^\s*iter #\s*(\d+) total cpu time/gm);
            if (iterOnCpu) {
                iterOnCpu.forEach(line => {
                    const m = line.match(/iter #\s*(\d+)/);
                    const n = m ? parseInt(m[1], 10) : 0;
                    if (Number.isFinite(n)) lastIter = Math.max(lastIter, n);
                });
            }

            const dynDone = (seg.match(/dynmat\.\d+\.\d+/gi) || []).length;
            if (dynDone > 0 && qIndex + 1 < nQTotal) {
                qIndex = Math.max(qIndex, Math.min(nQTotal - 1, Math.floor(dynDone / 4)));
            }

            let withinQ = Math.min(0.92, lastIter / 11);
            const ckQ = ctx?.phCurrentQ;
            if (ckQ != null && ckQ > 0) {
                const ckIndex = Math.max(0, ckQ - 1);
                if (ckIndex >= qIndex) {
                    qIndex = ckIndex;
                    if (lastIter < 1 && ctx.phStoppedIn) {
                        withinQ = Math.max(withinQ, phWithinQFromStoppedIn(ctx.phStoppedIn));
                    }
                }
            }
            let fraction = Math.min(0.97, (qIndex + withinQ) / nQTotal);
            if (!Number.isFinite(fraction) || fraction < 0.02) {
                fraction = Math.min(0.96, Math.max(0.02, nQInRun / nQTotal));
            }
            // JOB DONE d'une tranche last_q < nqs (ex. q 8 seul) ≠ grille finie.
            const gridComplete = lastQRun == null || lastQRun >= nQTotal;
            if (jobDoneSeg && gridComplete) {
                return { fraction: 1, detail: 'terminé', fromQ: true };
            }
            if (jobDoneSeg && !gridComplete) {
                fraction = Math.min(0.97, lastQRun / nQTotal);
            }

            const qDisplay = Math.min(nQTotal, Math.max(1, qIndex + 1));
            let detailExtra = lastIter ? ` · itér. ${lastIter}` : '';
            if (lastIter < 1 && ctx?.phStoppedIn) {
                detailExtra += ` · ${ctx.phStoppedIn}`;
            }
            const fromCk = ckQ != null && ckQ > 0;
            const detail = nQInRun >= 1 || qBase > 0 || fromCk
                ? `q ${qDisplay}/${nQTotal}${detailExtra}`
                : `q 0/${nQTotal}`;
            return { fraction, detail, fromQ: nQInRun >= 1 || qBase > 0 || fromCk };
        }
        if (type === 'scf' || type === 'nscf' || type === 'pw_forces') {
            const it = (text.match(/^\s*iteration #\s*\d+/gim) || []).length;
            const frac = it > 0 ? Math.min(0.92, it / 80) : 0.08;
            return { fraction: frac, detail: it ? `${it} itér.` : 'démarrage' };
        }
        if (type === 'epw') {
            return epwProgressFromOut(activeSeg || qeOutActiveSegment(text));
        }
        if (type === 'q2r' || type === 'matdyn') {
            return { fraction: 0.5, detail: type };
        }
        return { fraction: 0.05, detail: '…' };
    }

    /**
     * Si le job dépasse le plan mais que le % lu dans le .out est trop bas (journal
     * tronqué / silencieux), borne minimale cohérente avec le temps déjà passé.
     */
    function reconcileProgressWithElapsed(fRaw, elapsed, estimate, stepType) {
        let f = fRaw;
        let uncertain = false;
        let planOverrun = 1;
        if (estimate > 3600 && elapsed > 0) {
            planOverrun = elapsed / estimate;
        }
        const longRun = stepType === 'ph' || stepType === 'epw';
        if (longRun && planOverrun > 1.08 && f < 0.94) {
            const fMin = Math.min(0.94, planOverrun / (planOverrun + 1.05));
            if (f < fMin * 0.88 && f < 0.28) {
                f = fMin;
                uncertain = true;
            }
        }
        return { f, uncertain, planOverrun };
    }

    /**
     * Ajuste le plan ph.x après reprise : combine formule + cumul WALL du journal.
     */
    function calibratePhClockFromOut(text, ctx) {
        const wf = ctx?.workflow || 'classic';
        const prog = progressFromOutText('ph', text, ctx);
        const full = estimateStep('ph', wf, ctx);
        let estimateSec = full.seconds;
        const wall = phAccumulatedComputeSec(text);
        if (wall > 1800 && prog.fraction > 0.04 && prog.fraction < 0.98) {
            const projectedTotal = wall / prog.fraction;
            estimateSec = Math.max(estimateSec, projectedTotal);
        }
        return {
            estimateSec,
            progressFrac: prog.fraction,
            progressDetail: prog.detail,
            wallSec: wall,
        };
    }

    function remainingSeconds(clock) {
        if (!clock) return null;
        const now = clock.nowMs != null ? clock.nowMs : Date.now();
        const elapsed = (now - clock.startedAtMs) / 1000;
        const estimate = Math.max(0, clock.estimateSec || 0);
        const stepType = clock.type || '';
        let fRaw = clock.progressFrac ?? 0.02;
        if (!Number.isFinite(fRaw) || fRaw <= 0) fRaw = 0.02;
        const recon = reconcileProgressWithElapsed(fRaw, elapsed, estimate, stepType);
        fRaw = recon.f;
        let remainderUncertain = recon.uncertain;
        let remainderUnpredictable = false;
        const planOverrun = recon.planOverrun;
        const done = fRaw >= 0.995;
        const fClamp = Math.max(0.02, Math.min(0.99, fRaw));
        const useExtrap = !done && (fRaw >= 0.04 || (elapsed > 3600 && fRaw >= 0.025));
        let rem;
        if (done) {
            rem = 0;
        } else if (useExtrap) {
            rem = Math.max(0, (elapsed / fClamp) * (1 - fClamp));
        } else {
            rem = Math.max(0, estimate - elapsed);
        }
        const longSilent = stepType === 'ph' || stepType === 'epw';
        // Reprise mid-grille : le % (q 9/13) n'est pas le temps de CE processus.
        // Plan / WALL calibré empêche un « reste 5 min » alors qu'il reste 5 q.
        if (!done && longSilent && estimate > 7200) {
            rem = Math.max(rem, (1 - fClamp) * estimate);
        }
        // Extrapolation délirante (q mal lu) → plafond lié au temps déjà passé, pas au plan initial
        if (longSilent && useExtrap && fRaw < 0.22 && rem > elapsed * 2.8) {
            rem = Math.min(rem, elapsed * 2.2);
            remainderUncertain = true;
        }
        if (longSilent && planOverrun > 2.4 && fRaw < 0.18) {
            remainderUnpredictable = true;
            remainderUncertain = true;
        }
        if (!done && rem < 90 && elapsed > Math.max(7200, estimate * 0.45) && fRaw >= 0.06) {
            rem = Math.max(rem, Math.min(
                (elapsed / fClamp) * (1 - fClamp),
                elapsed * 2.5,
            ));
            if (rem > 120) remainderUncertain = true;
        }
        return {
            elapsed,
            remaining: rem,
            progress: fRaw,
            remainderUncertain,
            remainderUnpredictable,
            planOverrun,
            planSec: estimate,
        };
    }

    global.SupraTiming = {
        estimateStep,
        estimateWorkflow,
        estimateWorkflowRemaining,
        hostComputeScore,
        formatDuration,
        formatDurationRange,
        startedAtMsFromOutText,
        earliestStartedAtMsFromOutText,
        clockStartMsFromOutText,
        phAccumulatedComputeSec,
        phEffectiveStartMs,
        progressFromOutText,
        remainingSeconds,
        displayRemainingSeconds,
        kProd,
        phIrreducibleQCount,
        phOutActiveSegment,
        qeOutActiveSegment,
        phCumulativeWallSec,
        calibratePhClockFromOut,
        parsePhStatusRunXml,
        phWithinQFromStoppedIn,
        phQRangeFromOut,
        phSliceIncompleteFromOut,
    };
})(typeof window !== 'undefined' ? window : globalThis);

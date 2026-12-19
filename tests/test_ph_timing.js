/**
 * Tests unitaires supra_timing.js (ph.x reprise) — node tests/test_ph_timing.js
 */
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const timingPath = path.join(__dirname, '..', 'interface', 'supra_timing.js');
const sandbox = { globalThis: {} };
vm.runInNewContext(fs.readFileSync(timingPath, 'utf8'), sandbox);
const ST = sandbox.globalThis.SupraTiming;

const ctx = {
    workflow: 'classic',
    nat: 2,
    qPh: [4, 4, 4],
    kNscf: [24, 24, 24],
    nprocs: 2,
    nthreads: 1,
    cpuPhysical: 4,
    memGb: 11,
    mpirun: true,
};

const nIrr = ST.phIrreducibleQCount(ctx);
if (nIrr < 12 || nIrr > 15) {
    console.error('FAIL phIrreducibleQCount', nIrr);
    process.exit(1);
}

const sampleRecover = `
     ===== Supra-QE reprise 12 Dec 2026 13:44:55 (ph.x) =====
     Program PHONON v.7.6 starts on 12Dec2026 at 13:44:57
        6 /  13 q-points for this run, from  8 to 13:
     Calculation of q =    0.0000000   0.0000000   0.5000000
     PHONON       :   2d13h17m CPU   2d17h27m WALL
`;
const prog = ST.progressFromOutText('ph', sampleRecover, ctx);
if (prog.fraction < 0.5 || prog.fraction > 0.65) {
    console.error('FAIL progress recover fraction', prog.fraction, prog.detail);
    process.exit(1);
}

const wall = ST.phCumulativeWallSec(sampleRecover);
if (wall < 230000 || wall > 240000) {
    console.error('FAIL wall parse', wall);
    process.exit(1);
}

const cal = ST.calibratePhClockFromOut(sampleRecover, ctx);
if (cal.estimateSec < wall) {
    console.error('FAIL calibrate estimate', cal.estimateSec, wall);
    process.exit(1);
}

const statusXml = `<?xml version="1.0"?><Root><STATUS_PH>
  <STOPPED_IN>init_rep..</STOPPED_IN><CURRENT_Q>8</CURRENT_Q></STATUS_PH></Root>`;
const st = ST.parsePhStatusRunXml(statusXml);
if (!st || st.currentQ !== 8) {
    console.error('FAIL parsePhStatusRunXml', st);
    process.exit(1);
}
const ctxCk = { ...ctx, phCurrentQ: 8, phStoppedIn: 'init_rep..', phNQPoints: 13 };
const progCk = ST.progressFromOutText('ph', '\n', ctxCk);
if (progCk.fraction < 0.55 || progCk.fraction > 0.62) {
    console.error('FAIL checkpoint-only progress', progCk.fraction, progCk.detail);
    process.exit(1);
}

/* --- Chrono après reprise : temps calculé, pas temps écoulé depuis le 1er run --- */
const sampleResumed = `
     Program PHONON v.7.5 starts on 16Sep2026 at 13:50:42
     PHONON       :      8.31s CPU     13.22s WALL
     ===== Supra-QE reprise 02 Dec 2026 13:55:36 (ph.x) =====
     Program PHONON v.7.6 starts on  2Dec2026 at 13:55:37
     PHONON       :   2d13h17m CPU   2d17h27m WALL
     ===== Supra-QE reprise 12 Dec 2026 13:44:55 (ph.x) =====
     Program PHONON v.7.6 starts on 12Dec2026 at 13:44:57
        6 /  13 q-points for this run, from  8 to 13:
     Calculation of q =    0.0000000   0.0000000   0.5000000
      iter #   7 total cpu time :262404.1 secs   av.it.:   8.9
`;
const acc = ST.phAccumulatedComputeSec(sampleResumed);
if (Math.round(acc) !== 262404) {
    console.error('FAIL phAccumulatedComputeSec', acc);
    process.exit(1);
}

const nowMs = Date.parse('2026-12-12T14:30:00Z');
const startMs = ST.clockStartMsFromOutText('ph', sampleResumed, {
    nowMs,
    lastWriteMs: nowMs - 10 * 60 * 1000,
    maxWaitSec: 4 * 3600,
});
const elapsedH = (nowMs - startMs) / 3600000;
// 72,9 h calculées + 10 min de journal silencieux — et non ~3 mois.
if (elapsedH < 72 || elapsedH > 74) {
    console.error('FAIL clockStartMsFromOutText ph', elapsedH);
    process.exit(1);
}

const remResumed = ST.remainingSeconds({
    startedAtMs: startMs, estimateSec: cal.estimateSec,
    progressFrac: 0.552, type: 'ph', nowMs,
});
const remH = remResumed.remaining / 3600;
if (remH < 30 || remH > 90) {
    console.error('FAIL remaining after resume (h)', remH);
    process.exit(1);
}

// pw.x repris : on part du dernier lancement, pas du premier.
const pwResumed = `
     Program PWSCF v.7.6 starts on  2Dec2026 at 10:00:00
     ===== Supra-QE reprise 12 Dec 2026 13:00:00 (pw.x) =====
     Program PWSCF v.7.6 starts on 12Dec2026 at 13:00:01
`;
const pwStart = ST.clockStartMsFromOutText('nscf', pwResumed, { nowMs });
if (new Date(pwStart).getUTCDate() !== 12) {
    console.error('FAIL clockStartMsFromOutText pw', new Date(pwStart).toISOString());
    process.exit(1);
}

// Journal sans reprise : premier démarrage conservé.
const pwSingle = '     Program PWSCF v.7.6 starts on 12Dec2026 at 13:00:01\n';
if (ST.clockStartMsFromOutText('scf', pwSingle, { nowMs }) == null) {
    console.error('FAIL clockStartMsFromOutText single run');
    process.exit(1);
}

const samplePrevJobDone = `
     ===== Supra-QE reprise 16 Dec 2026 09:01:54 (ph.x) =====
        1 /  13 q-points for this run, from  8 to  8:
     Calculation of q =    0.0000000   0.0000000   0.5000000
   JOB DONE.
     ===== Supra-QE reprise 16 Dec 2026 14:20:12 (ph.x) =====
        5 /  13 q-points for this run, from  9 to 13:
     Calculation of q =    0.0000000   0.7500000  -0.2500000
     Band Structure Calculation
`;
const progLive = ST.progressFromOutText('ph', samplePrevJobDone, ctx);
if (progLive.fraction >= 0.99 || progLive.detail === 'terminé') {
    console.error('FAIL JOB DONE old slice must not be 100%', progLive);
    process.exit(1);
}
if (progLive.fraction < 0.58 || progLive.fraction > 0.78) {
    console.error('FAIL live q9 progress', progLive.fraction, progLive.detail);
    process.exit(1);
}

const sampleSlice8Done = `
     ===== Supra-QE reprise 16 Dec 2026 09:01:54 (ph.x) =====
        1 /  13 q-points for this run, from  8 to  8:
     Calculation of q =    0.0000000   0.0000000   0.5000000
   JOB DONE.
`;
const progSlice8 = ST.progressFromOutText('ph', sampleSlice8Done, ctx);
if (progSlice8.fraction >= 0.99 || progSlice8.detail === 'terminé') {
    console.error('FAIL last_q=8 JOB DONE must not be 100%', progSlice8);
    process.exit(1);
}
if (!ST.phSliceIncompleteFromOut(sampleSlice8Done)) {
    console.error('FAIL phSliceIncompleteFromOut last_q=8');
    process.exit(1);
}
if (ST.phSliceIncompleteFromOut(samplePrevJobDone)) {
    console.error('FAIL live 9–13 must not be slice-incomplete');
    process.exit(1);
}
const fullGridDone = `
     ===== Supra-QE reprise 16 Dec 2026 14:20:12 (ph.x) =====
        5 /  13 q-points for this run, from  9 to 13:
     Calculation of q =    0.0000000   0.7500000  -0.2500000
   JOB DONE.
`;
if (ST.phSliceIncompleteFromOut(fullGridDone)) {
    console.error('FAIL last_q=13 of 13 is complete');
    process.exit(1);
}
if (ST.progressFromOutText('ph', fullGridDone, ctx).fraction < 0.99) {
    console.error('FAIL last_q=nqs JOB DONE is 100%', ST.progressFromOutText('ph', fullGridDone, ctx));
    process.exit(1);
}

const sampleDynmatInflate = `
     13 /  13 q-points for this run, from  1 to 13:
     dynmat.1.1 dynmat.2.1 dynmat.3.1 dynmat.4.1 dynmat.5.1
     dynmat.6.1 dynmat.7.1 dynmat.8.1 dynmat.9.1 dynmat.10.1
     dynmat.11.1 dynmat.12.1 dynmat.13.1 dynmat.1.2 dynmat.2.2
     dynmat.3.2 dynmat.4.2 dynmat.5.2 dynmat.6.2 dynmat.7.2
     dynmat.8.2 dynmat.9.2 dynmat.10.2 dynmat.11.2 dynmat.12.2
     dynmat.13.2 dynmat.1.3 dynmat.2.3 dynmat.3.3 dynmat.4.3
     dynmat.5.3 dynmat.6.3 dynmat.7.3 dynmat.8.3 dynmat.9.3
     dynmat.10.3 dynmat.11.3 dynmat.12.3 dynmat.13.3 dynmat.1.4
     dynmat.2.4 dynmat.3.4 dynmat.4.4 dynmat.5.4 dynmat.6.4
     dynmat.7.4 dynmat.8.4 dynmat.9.4 dynmat.10.4 dynmat.11.4
     dynmat.12.4 dynmat.13.4
   JOB DONE.
     ===== Supra-QE reprise 16 Dec 2026 14:20:12 (ph.x) =====
        5 /  13 q-points for this run, from  9 to 13:
     Calculation of q =    0.0000000   0.7500000  -0.2500000
`;
const progInfl = ST.progressFromOutText('ph', sampleDynmatInflate, ctx);
if (progInfl.fraction >= 0.9 || !/q 9\/13/.test(progInfl.detail)) {
    console.error('FAIL dynmat old slice must not inflate to ~100%', progInfl);
    process.exit(1);
}

const remLive = ST.remainingSeconds({
    startedAtMs: nowMs - 8 * 60 * 1000,
    estimateSec: 2 * 86400,
    progressFrac: progLive.fraction,
    type: 'ph',
    nowMs,
});
if (remLive.remaining < 8 * 3600) {
    console.error('FAIL remaining q9–13 must not be minutes', remLive.remaining / 60);
    process.exit(1);
}

const remFakeDone = ST.remainingSeconds({
    startedAtMs: nowMs - 65 * 3600 * 1000,
    estimateSec: 2 * 86400,
    progressFrac: 1,
    type: 'ph',
    nowMs,
});
if (remFakeDone.remaining > 60) {
    console.error('FAIL fake 100% leftover remaining', remFakeDone.remaining / 60);
    process.exit(1);
}

/* --- EPW : étapes du journal, pas un 12 % fixe, pas JOB DONE --- */
const epwStart = '     Program EPW v.6.1 starts on 18Dec2026 at 18:31:55\n';
const epwProg0 = ST.progressFromOutText('epw', epwStart, ctx);
if (epwProg0.fraction > 0.15 || epwProg0.detail === 'ph.x') {
    console.error('FAIL epw start fraction', epwProg0);
    process.exit(1);
}

const epwMid = epwStart
    + '     Calculating kgmap\n     Progress kgmap: ####\n'
    + '     irreducible q point #    4\n';
const epwProgQ = ST.progressFromOutText('epw', epwMid, ctx);
if (epwProgQ.fraction < 0.40 || epwProgQ.fraction > 0.53 || !/q irr/.test(epwProgQ.detail)) {
    console.error('FAIL epw irr-q must outrank leftover kgmap', epwProgQ);
    process.exit(1);
}

const epwLam = epwMid
    + '     Finish writing .ephmat files\n'
    + '     Electron-phonon coupling strength =    0.2320395\n';
const epwProgL = ST.progressFromOutText('epw', epwLam, ctx);
if (Math.abs(epwProgL.fraction - 0.78) > 0.02 || epwProgL.detail !== 'λ') {
    console.error('FAIL epw lambda stage', epwProgL);
    process.exit(1);
}

const epwDone = epwLam + '     Total program execution      12.0 secs CPU\n';
const epwProgD = ST.progressFromOutText('epw', epwDone, ctx);
if (epwProgD.fraction < 0.995) {
    console.error('FAIL epw Total program execution is done', epwProgD);
    process.exit(1);
}

console.log('OK ph timing tests', {
    nIrr,
    fraction: prog.fraction,
    wall,
    estimateSec: cal.estimateSec,
    checkpointFraction: progCk.fraction,
});
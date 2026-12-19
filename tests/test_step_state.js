/* Machine d'états d'une étape QE — pipeline, cartes, badges (supra_state.js). */
const assert = require('assert');
const path = require('path');

require(path.join(__dirname, '..', 'interface', 'supra_state.js'));
const S = globalThis.SupraStepState;

const ctx = (st, extra = {}) => ({ st, ...extra });

// --- Terminé -------------------------------------------------------------
assert.strictEqual(S.stepState(ctx({ done: true })), 'done');
assert.strictEqual(S.stepRunning(ctx({ done: true, host_running: true })), false,
    'une étape JOB DONE ne tourne plus, même si un processus traîne');

// --- ph.x en cours, journal silencieux (cas Nb) --------------------------
const phQuiet = { exists: true, running: true, host_running: true, host_cpu: true, log_quiet: true };
assert.strictEqual(S.stepRunning(ctx(phQuiet)), true);
assert.strictEqual(S.stepState(ctx(phQuiet)), 'running_quiet');
assert.deepStrictEqual(S.visualForState('running_quiet'), { dataState: 'running_quiet', label: 'en cours' });

// --- Pas de récursion : stepRunning ne consulte jamais stepState ---------
const plain = { exists: true, running: true };
assert.strictEqual(S.stepState(ctx(plain)), 'running');

// --- Journal figé sans processus : à confirmer, pas « en cours » ---------
const stale = { exists: true, log_inactive: true };
assert.strictEqual(S.stepRunning(ctx(stale)), false);
assert.strictEqual(S.stepState(ctx(stale)), 'log_inactive');
assert.strictEqual(S.isActiveState('log_inactive'), false,
    'log_inactive ne doit pas masquer le bouton Lancer');

// --- Reprise prioritaire sur « journal figé » ----------------------------
const resumable = { exists: true, log_inactive: true, resumable: true, resume_kind: 'ph_recover' };
assert.strictEqual(S.stepState(ctx(resumable)), 'interrupted');
assert.strictEqual(S.visualForState('interrupted').dataState, 'interrupted',
    'interrupted ne doit pas pulser comme « en cours »');

// --- Faux « en cours » : running=true mais reprise possible, pas de PID ---
const fauxRun = {
    exists: true, running: true, resumable: true, resume_kind: 'ph_recover',
    host_running: false, host_cpu: false,
};
assert.strictEqual(S.stepRunning(ctx(fauxRun)), false,
    'sans processus, resumable ne doit pas compter comme en cours');
assert.strictEqual(S.stepState(ctx(fauxRun)), 'interrupted');

// --- Erreur QE -----------------------------------------------------------
assert.strictEqual(S.stepState(ctx({ exists: true, failed: true, has_error: true })), 'failed');
assert.deepStrictEqual(S.visualForState('failed'), { dataState: 'error', label: 'erreur QE' },
    'un planté QE ne doit pas s’afficher « interrompu » (ça ressemble à une pause)');
// Disque plein : checkpoint encore là → Reprendre reste l'action, pas « en cours ».
const diskFull = {
    exists: true, resumable: true, resume_kind: 'ph_recover',
    has_error: true, error_kind: 'disk_full', failed: true,
    host_running: false, host_cpu: false,
};
assert.strictEqual(S.stepState(ctx(diskFull)), 'interrupted');

// --- Chaîne non lue ------------------------------------------------------
assert.strictEqual(S.stepState(ctx(null)), 'ready');
assert.strictEqual(S.stepState(ctx(null, { blocked: true })), 'blocked');
assert.strictEqual(S.stepState(ctx(null, { uiRunning: true })), 'running');

// --- blocked paresseux ---------------------------------------------------
let blockedCalls = 0;
S.stepState(ctx({ done: true }, { blocked: () => { blockedCalls += 1; return true; } }));
assert.strictEqual(blockedCalls, 0, 'chainBlockers ne doit pas être évalué pour une étape terminée');

// --- Surveillance forcée après diagnostic --------------------------------
assert.strictEqual(S.stepState(ctx({ exists: true }, { frozenWatch: true })), 'running_quiet');

// --- Prochaine étape à lancer (cas Nb : SCF fini, ph en cours) -----------
const wf = ['scf', 'ph', 'nscf', 'epw'];
const nbStates = { scf: 'done', ph: 'running_quiet', nscf: 'blocked', epw: 'blocked' };
assert.strictEqual(
    S.nextLaunchStep(wf, t => nbStates[t], { chainRead: true }), null,
    'aucune étape à lancer pendant que ph.x tourne');
assert.strictEqual(S.focusStep(wf, t => nbStates[t], { chainRead: true }), 'ph');

// Chaîne non lue : ne jamais annoncer le SCF comme prochaine étape.
assert.strictEqual(
    S.nextLaunchStep(wf, () => 'ready', { chainRead: false }), null);
assert.strictEqual(S.focusStep(wf, () => 'ready', { chainRead: false }), null);

// ph terminé : la prochaine étape est le NSCF, pas le SCF.
const afterPh = { scf: 'done', ph: 'done', nscf: 'ready', epw: 'blocked' };
assert.strictEqual(S.nextLaunchStep(wf, t => afterPh[t], { chainRead: true }), 'nscf');
assert.strictEqual(S.focusStep(wf, t => afterPh[t], { chainRead: true }), 'nscf');

// Tout terminé : plus rien à lancer ni à mettre en avant.
assert.strictEqual(S.nextLaunchStep(wf, () => 'done', { chainRead: true }), null);
assert.strictEqual(S.focusStep(wf, () => 'done', { chainRead: true }), null);

// --- Badges des sections de paramètres -----------------------------------
assert.strictEqual(S.badgeKind('completed'), 'ok');
assert.strictEqual(S.badgeKind('running_quiet'), 'warn');
assert.strictEqual(S.badgeKind('error'), 'err');
assert.strictEqual(S.badgeKind('ready'), '');

console.log('OK step state tests');

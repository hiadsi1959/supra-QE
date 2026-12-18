/* ===========================================================================
 *  supra_state.js — Machine d'états d'une étape QE (SCF, ph.x, NSCF, epw.x…)
 *
 *  Source unique pour tous les affichages : pipeline du haut, pipeline des
 *  cartes, cartes de calcul, lignes « Vérification de l'enchaînement » et
 *  badges des sections de paramètres. Les fonctions sont pures : elles ne
 *  lisent que le contexte reçu, jamais APP ni le DOM.
 * ========================================================================= */
(function (global) {
    'use strict';

    /** États possibles d'une étape. */
    const STATES = [
        'done', 'running', 'running_quiet', 'log_inactive',
        'interrupted', 'failed', 'ready', 'blocked',
    ];

    /**
     * États « le calcul tourne ». `log_inactive` en est exclu : le journal ne
     * bouge plus ET aucun processus n'est détecté, donc l'étape est à vérifier,
     * pas à considérer comme active (sinon elle masque le bouton Lancer).
     */
    const ACTIVE_STATES = new Set(['running', 'running_quiet']);

    function isActiveState(state) {
        return ACTIVE_STATES.has(state);
    }

    function blockedFromCtx(ctx) {
        const b = ctx && ctx.blocked;
        return typeof b === 'function' ? !!b() : !!b;
    }

    /**
     * L'étape tourne-t-elle réellement ?
     *
     * ctx = {
     *   st:          entrée APP.chain.steps[step] (null si chaîne non lue),
     *   uiRunning:   job lancé depuis l'interface pour cette étape,
     *   frozenWatch: surveillance forcée par l'utilisateur après diagnostic,
     * }
     *
     * Ne dépend pas de stepState : c'est stepState qui dépend d'elle.
     */
    function stepRunning(ctx) {
        const st = (ctx && ctx.st) || null;
        if (ctx && ctx.uiRunning) return true;
        if (!st || st.done) return false;
        if (ctx && ctx.frozenWatch) return true;
        // Checkpoint ph.x / restart pw.x sans binaire vivant → reprise, pas « en cours ».
        if (st.resumable && !st.host_running && !st.host_cpu) {
            return !!(st.log_quiet && (st.host_running || st.host_cpu));
        }
        return !!(st.host_running || st.host_cpu || st.log_quiet || st.running);
    }

    /** État affiché d'une étape — voir STATES. */
    function stepState(ctx) {
        const st = (ctx && ctx.st) || null;
        if (st && st.done) return 'done';
        if (stepRunning(ctx)) {
            const quiet = !!(st && (st.log_quiet || st.host_cpu))
                || !!(ctx && ctx.frozenWatch);
            return quiet ? 'running_quiet' : 'running';
        }
        if (!st) return blockedFromCtx(ctx) ? 'blocked' : 'ready';
        // Reprise possible (checkpoint ph.x / restart pw.x) : action la plus utile.
        if (st.resumable && !st.host_running) return 'interrupted';
        if (st.log_inactive) return 'log_inactive';
        if (st.failed) return 'failed';
        return blockedFromCtx(ctx) ? 'blocked' : 'ready';
    }

    /** Libellé + data-state partagés par le pipeline, les cartes et les badges. */
    function visualForState(state) {
        switch (state) {
            case 'done':          return { dataState: 'completed', label: 'terminé' };
            case 'running':       return { dataState: 'running', label: 'en cours' };
            case 'running_quiet': return { dataState: 'running_quiet', label: 'en cours' };
            case 'log_inactive':  return { dataState: 'error', label: 'journal figé' };
            case 'interrupted':   return { dataState: 'interrupted', label: 'reprise' };
            case 'failed':        return { dataState: 'error', label: 'interrompu' };
            case 'ready':         return { dataState: 'ready', label: 'prêt' };
            case 'blocked':
            default:              return { dataState: 'ready', label: 'en attente' };
        }
    }

    /** Classe du badge des sections de paramètres (collapsibles). */
    function badgeKind(dataState) {
        if (dataState === 'completed') return 'ok';
        if (dataState === 'running' || dataState === 'running_quiet') return 'warn';
        if (dataState === 'error') return 'err';
        return '';
    }

    /**
     * Première étape réellement lançable.
     *
     * steps   : types d'étapes dans l'ordre du workflow
     * resolve : type → état (stepState)
     * opts    : { chainRead: la chaîne a été lue au moins une fois }
     *
     * Rien n'est proposé tant que la chaîne n'est pas lue (sinon le SCF est
     * annoncé « prochaine étape » alors qu'il est déjà terminé) ni pendant
     * qu'une étape tourne.
     */
    function nextLaunchStep(steps, resolve, opts = {}) {
        if (!opts.chainRead) return null;
        const states = (steps || []).map(s => ({ step: s, state: resolve(s) }));
        if (states.some(s => isActiveState(s.state))) return null;
        const hit = states.find(s => s.state !== 'done' && !isActiveState(s.state));
        return hit ? hit.step : null;
    }

    /** Étape à mettre en avant : celle qui tourne, sinon la première non terminée. */
    function focusStep(steps, resolve, opts = {}) {
        const states = (steps || []).map(s => ({ step: s, state: resolve(s) }));
        const active = states.find(s => isActiveState(s.state));
        if (active) return active.step;
        if (!opts.chainRead) return null;
        const pending = states.find(s => s.state !== 'done');
        return pending ? pending.step : null;
    }

    global.SupraStepState = {
        STATES,
        isActiveState,
        stepRunning,
        stepState,
        visualForState,
        badgeKind,
        nextLaunchStep,
        focusStep,
    };
})(typeof window !== 'undefined' ? window : globalThis);

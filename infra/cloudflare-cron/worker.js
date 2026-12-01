/**
 * Déclencheurs planifiés Cloudflare (offre gratuite) pour le backend Render.
 *
 * Réveil : l'instance gratuite de Render s'endort après 15 min sans requête,
 * et la première requête suivante attend 30 à 60 s. Pendant les heures de
 * travail (voir wrangler.toml), on appelle /api/v1/health/ toutes les 10 min :
 * réponse immédiate, sans base de données, juste pour garder le serveur éveillé.
 * Une seule instance tournant 24 h/24 tient dans les 750 h gratuites par mois.
 *
 * L'appel est attendu directement (pas via ctx.waitUntil, limité à 30 s après
 * la fin du handler) : un serveur endormi met parfois plus de 30 s à répondre.
 * Le temps d'attente réseau ne compte pas dans le temps de calcul facturé.
 */
const TIMEOUT_MS = 90_000;

export default {
  async scheduled(event, env) {
    const started = Date.now();
    try {
      const res = await fetch(`${env.BACKEND_URL}/api/v1/health/`, {
        headers: { "User-Agent": "sokens-keepalive" },
        signal: AbortSignal.timeout(TIMEOUT_MS),
      });
      console.log(`health ${res.status} en ${Date.now() - started} ms`);
    } catch (err) {
      console.log(`health échec après ${Date.now() - started} ms : ${err}`);
    }
  },
};

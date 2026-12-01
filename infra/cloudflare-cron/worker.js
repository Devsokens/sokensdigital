/**
 * Déclencheurs planifiés Cloudflare (offre gratuite) pour le backend Render.
 *
 * Réveil : l'instance gratuite de Render s'endort après 15 min sans requête,
 * et la première requête suivante attend 30 à 60 s. Pendant les heures de
 * travail (voir wrangler.toml), on appelle /api/v1/health/ toutes les 10 min :
 * réponse immédiate, sans base de données, juste pour garder le serveur éveillé.
 * Une seule instance tournant 24 h/24 tient dans les 750 h gratuites par mois.
 */
export default {
  async scheduled(event, env, ctx) {
    ctx.waitUntil(
      fetch(`${env.BACKEND_URL}/api/v1/health/`, { headers: { "User-Agent": "sokens-keepalive" } })
        .then((res) => console.log(`health ${res.status}`))
        .catch((err) => console.log(`health échec : ${err}`)),
    );
  },
};

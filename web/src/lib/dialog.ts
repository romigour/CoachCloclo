/** Comportement commun des fenêtres (`use:dialog` sur l'élément `role="dialog"`) : le focus y entre à
 * l'ouverture, y reste avec Tab, et revient à la fermeture au bouton qui l'a ouverte ; Échap ferme, sauf
 * pendant un envoi (`busy`). */

type Options = { onclose?: () => void; busy?: boolean };

const FOCUSABLE = "a[href], button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), summary";

export function dialog(node: HTMLElement, options: Options) {
  const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  node.tabIndex = -1; // la fenêtre elle-même : son titre est lu, et aucun clavier ne s'ouvre sur téléphone
  node.focus();

  function keydown(e: KeyboardEvent) {
    if (e.key === "Escape" && !options.busy) {
      e.preventDefault();
      options.onclose?.();
    } else if (e.key === "Tab") {
      const items = [...node.querySelectorAll<HTMLElement>(FOCUSABLE)];
      const [first, last] = [items[0], items[items.length - 1]];
      const active = document.activeElement;
      const outside = !node.contains(active);
      const target = e.shiftKey ? (outside || active === node || active === first) && last : (outside || active === last) && first;
      if (target) {
        e.preventDefault();
        target.focus();
      }
    }
  }
  // sur le document : un bouton désactivé pendant l'envoi perd le focus, qui sort alors de la fenêtre
  document.addEventListener("keydown", keydown);

  return {
    update(next: Options) {
      options = next;
    },
    destroy() {
      document.removeEventListener("keydown", keydown);
      if (opener?.isConnected) opener.focus();
    },
  };
}

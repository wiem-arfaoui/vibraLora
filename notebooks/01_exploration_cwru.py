# %% [markdown]
# # Exploration du jeu de données CWRU
#
# Objectif (Phase 0) : lire les fichiers .mat, comparer un roulement sain
# et un roulement défectueux, et vérifier que les indicateurs et le spectre
# d'enveloppe font bien la différence.
#
# Dans VS Code, chaque bloc `# %%` peut être exécuté comme une cellule
# (« Run Cell »). On peut aussi lancer le fichier entier depuis la racine :
#     python notebooks/01_exploration_cwru.py

# %%
import sys
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np

RACINE = Path(__file__).resolve().parents[1] if "__file__" in globals() else Path.cwd().parent
sys.path.insert(0, str(RACINE))

from node_sim.cwru import ETATS, FREQ_ECHANTILLONNAGE as FS, charger_signal
from processor.diagnosis import frequences_defaut
from processor.features import indicateurs_temporels, spectre_enveloppe

CHARGE = 0  # HP

# %% Indicateurs temporels pour les 4 états
for etat in ETATS:
    signal, vitesse = charger_signal(etat, CHARGE)
    ind = indicateurs_temporels(signal)
    print(f"{etat:10s} {len(signal):7d} éch.  {vitesse:.0f} tr/min  "
          f"RMS={ind['rms']:.3f} g  FC={ind['facteur_crete']:.2f}  K={ind['kurtosis']:.2f}")

# %% Signal temporel : sain vs bague extérieure (0,1 s)
sain, _ = charger_signal("sain", CHARGE)
defaut, vitesse = charger_signal("bague_ext", CHARGE)
n = int(0.1 * FS)
t = np.arange(n) / FS * 1000  # en ms

fig, axes = plt.subplots(3, 1, figsize=(11, 9))
axes[0].plot(t, sain[:n], lw=0.7, label="sain")
axes[0].plot(t, defaut[:n], lw=0.7, alpha=0.8, label="bague extérieure")
axes[0].set(xlabel="temps (ms)", ylabel="accélération (g)", title=f"Signal temporel, charge {CHARGE} HP")
axes[0].legend()

# %% Spectre d'enveloppe avec les fréquences de défaut
freqs = frequences_defaut(vitesse)
for ax, (nom, x) in zip(axes[1:], [("sain", sain), ("bague extérieure", defaut)]):
    f, a = spectre_enveloppe(x[:FS], FS)  # 1 s de signal -> résolution 1 Hz
    zone = f <= 500
    ax.plot(f[zone], a[zone], lw=0.8)
    for defaut_nom, couleur in [("BPFO", "tab:red"), ("BSF", "tab:green"), ("BPFI", "tab:purple")]:
        ax.axvline(freqs[defaut_nom], color=couleur, ls="--", lw=1, label=f"{defaut_nom} {freqs[defaut_nom]:.0f} Hz")
    ax.set(xlabel="fréquence (Hz)", ylabel="amplitude", title=f"Spectre d'enveloppe – {nom}")
    ax.legend(loc="upper right")

fig.tight_layout()
sortie = RACINE / "docs" / "figures" / "exploration_cwru.png"
sortie.parent.mkdir(parents=True, exist_ok=True)
fig.savefig(sortie, dpi=120)
print(f"Figure enregistrée : {sortie}")
plt.show()

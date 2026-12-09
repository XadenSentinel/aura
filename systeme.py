# -*- coding: utf-8 -*-
"""
systeme.py — Ce qui se passe sur le PC, pour l'afficher dans le dock :

  • la musique en cours (Spotify, YouTube dans le navigateur, Deezer...) :
    titre, artiste, pochette, et les boutons lecture / pause / suivant ;
  • le son : volume, muet, casque ou haut-parleurs ;
  • le réseau : Wi-Fi (avec la force du signal), câble, ou pas de connexion.

Comment ça reste à ~0 % de CPU :
  • musique et réseau : c'est WINDOWS qui nous prévient quand ça change
    (événements), on ne vérifie rien en boucle ;
  • le son : on jette un œil toutes les 2 s, et SEULEMENT pendant que le dock
    est visible (c'est le dock qui demande).

La musique et le réseau utilisent les paquets « winrt » (voir LISEZMOI).
S'ils ne sont pas installés, Aura marche quand même : ces infos sont juste masquées.
"""

import asyncio
import logging
import threading
import time

from PySide6.QtCore import QObject, Signal

import windows_api as wa

log = logging.getLogger("aura")


class Systeme(QObject):
    """Module d'Aura (service « systeme ») : les autres modules s'abonnent à ses signaux."""

    musique_changee = Signal(object)     # dict (titre, artiste, en_lecture, appli, pochette) ou None
    reseau_change = Signal(object)       # dict (type: 'wifi'|'cable'|'aucun', barres, nom, internet)
    notifications_changees = Signal(object)   # dict (etat: 'ok'|'refus'|'absent', liste: [...])
    nouvelle_notification = Signal(object)    # une notif qui vient d'arriver (pour les bulles)

    def __init__(self, noyau):
        super().__init__()
        self.noyau = noyau
        self._pause_notifs = 3.0 if noyau.reglage("mode_leger") else 2.0   # petit PC : notifs lues toutes les 3 s
        self.musique = None
        self.reseau = None
        self.notifications = {"etat": "absent", "liste": []}
        self._son = None
        self._son_cache = (0.0, None)
        self._son_appli = None
        self._son_appli_cache = (0.0, None, None)
        self._boucle = None
        self._fil = None
        self._session = None

    # ------------------------------------------------------------------ module
    def demarrer(self):
        self.noyau.services["systeme"] = self
        try:
            self._son = wa.VolumeWindows()
            self._son_appli = wa.VolumeAppli(self._son)
        except Exception as e:
            log.warning("Son : impossible de lire le volume (%s).", e)
        self._fil = threading.Thread(target=self._fil_winrt, name="aura-winrt", daemon=True)
        self._fil.start()

    def arreter(self):
        if self._boucle is not None:
            self._boucle.call_soon_threadsafe(self._boucle.stop)

    # ------------------------------------------------------------------ son (fil principal)
    def son(self):
        """(volume 0..1, muet, nom, casque) — relu au plus une fois par seconde."""
        if self._son is None:
            return None
        quand, valeur = self._son_cache
        if time.monotonic() - quand > 1.0:
            valeur = self._son.lire()
            self._son_cache = (time.monotonic(), valeur)
        return valeur

    def regler_volume(self, delta):
        etat = self.son()
        if etat is None:
            return None
        self._son.regler(round((etat[0] + delta) * 50) / 50)      # pas de 2 %
        self._son_cache = (0.0, None)
        return self.son()

    def basculer_muet(self):
        etat = self.son()
        if etat is not None:
            self._son.couper(not etat[1])
            self._son_cache = (0.0, None)

    # ------------------------------------------------------------------ son de l'appli qui joue la musique
    def son_musique(self):
        """(volume 0..1, muet, 'appli') de l'appli qui joue la musique (Edge, Spotify…),
        ou (volume, muet, None) = volume général du PC si on ne trouve pas son son."""
        appli = (self.musique or {}).get("appli") or ""
        if self._son_appli is not None and appli:
            quand, cle, valeur = self._son_appli_cache
            if cle != appli or time.monotonic() - quand > 1.0:
                try:
                    valeur = self._son_appli.lire(appli)
                except Exception as e:
                    log.warning("Son de l'appli : erreur %r", e)
                    valeur = None
                self._son_appli_cache = (time.monotonic(), appli, valeur)
                if cle != appli:
                    log.info("Son de l'appli « %s » : %s (sessions son vues : %s)", appli,
                             "trouvé, volume %d %%" % round(valeur[0] * 100) if valeur else "PAS trouvé → volume général",
                             ", ".join(self._son_appli.vus) or "aucune")
            if valeur is not None:
                return valeur[0], valeur[1], appli
        etat = self.son()
        return (etat[0], etat[1], None) if etat else None

    def regler_volume_musique(self, delta):
        etat = self.son_musique()
        if etat is None:
            return
        if etat[2] is None:
            self.regler_volume(delta)
            return
        ok = self._son_appli.regler(etat[2], niveau=round((etat[0] + delta) * 50) / 50)
        self._son_appli_cache = (time.monotonic() - 2, etat[2], None)

    def basculer_muet_musique(self):
        etat = self.son_musique()
        if etat is None:
            return
        if etat[2] is None:
            self.basculer_muet()
            return
        self._son_appli.regler(etat[2], muet=not etat[1])
        self._son_appli_cache = (time.monotonic() - 2, etat[2], None)

    # ------------------------------------------------------------------ musique : commandes
    def _commande(self, nom):
        if self._boucle is None or self._session is None:
            return
        session = self._session

        async def _faire():
            try:
                await getattr(session, nom)()
            except Exception as e:
                log.info("Musique : commande %s refusée (%s).", nom, e)
        asyncio.run_coroutine_threadsafe(_faire(), self._boucle)

    def lecture_pause(self):
        # Réaction immédiate à l'écran ; Windows confirmera juste après
        if self.musique:
            self.musique = dict(self.musique, en_lecture=not self.musique["en_lecture"])
            self.musique_changee.emit(self.musique)
        self._commande("try_toggle_play_pause_async")

    def suivant(self):
        self._commande("try_skip_next_async")

    def precedent(self):
        self._commande("try_skip_previous_async")

    # ------------------------------------------------------------------ notifications Windows
    # Lues seulement quand le panneau calendrier est ouvert (pas de surveillance en continu).
    def lire_notifications(self):
        self._lancer_coroutine(self._lire_notifications)

    def effacer_notification(self, ident=None):
        """ident = None → tout effacer. Ça les retire aussi du centre de notifications de Windows."""
        async def _effacer():
            try:
                ecouteur = self._ecouteur()
                if ident is None:
                    ecouteur.clear_notifications()
                else:
                    ecouteur.remove_notification(ident)
            except Exception as e:
                log.info("Notifications : effacement impossible (%s).", e)
            await self._lire_notifications()
        self._lancer_coroutine(_effacer)

    def _lancer_coroutine(self, fabrique):
        if self._boucle is not None:
            self._boucle.call_soon_threadsafe(lambda: asyncio.ensure_future(fabrique()))
        else:
            self.notifications_changees.emit(self.notifications)

    @staticmethod
    def _ecouteur():
        from winrt.windows.ui.notifications.management import UserNotificationListener
        return UserNotificationListener.current

    @staticmethod
    def _decrire(n, KnownNotificationBindings):
        """Une notification Windows → un petit dict lisible."""
        try:
            appli = ""
            try:
                appli = n.app_info.display_info.display_name
            except Exception:
                pass
            textes = []
            lien = n.notification.visual.get_binding(KnownNotificationBindings.toast_generic)
            if lien is not None:
                textes = [t.text for t in lien.get_text_elements() if t.text]
            quand = n.creation_time
            try:
                quand = quand.astimezone()
                heure = f"{quand.hour:02d}:{quand.minute:02d}"
                tri = quand.timestamp()
            except Exception:
                heure, tri = "", 0
            return {"id": n.id, "appli": appli or "Notification", "titre": textes[0] if textes else "",
                    "texte": " ".join(textes[1:]), "heure": heure, "tri": tri}
        except Exception:
            return None

    # --- surveillance pour les bulles : un coup d'œil toutes les 2 s (Windows ne prévient pas
    #     les applis de bureau quand une notif arrive). On ne lit QUE les notifs nouvelles.
    def surveiller_notifications(self):
        self._veut_surveiller = True
        if self._boucle is not None:
            self._lancer_coroutine(self._boucle_surveillance)

    async def _boucle_surveillance(self):
        if getattr(self, "_surveille", False):
            return
        self._surveille = True
        try:
            from winrt.windows.ui.notifications import KnownNotificationBindings, NotificationKinds
            ecouteur = self._ecouteur()
        except Exception as e:
            log.info("Bulles de notification : indisponibles (%s).", e)
            return
        vus = None
        while True:
            try:
                if int(ecouteur.get_access_status()) == 1:
                    liste = await ecouteur.get_notifications_async(NotificationKinds.TOAST)
                    ids = set()
                    for n in liste:
                        ids.add(n.id)
                        if vus is not None and n.id not in vus:
                            d = self._decrire(n, KnownNotificationBindings)
                            if d is not None:
                                d["logo"] = await self._logo(n)
                                self.nouvelle_notification.emit(d)
                    vus = ids          # au tout premier passage : les anciennes ne font pas de bulle
            except Exception as e:
                log.info("Bulles de notification : lecture ratée (%s).", e)
            await asyncio.sleep(self._pause_notifs)

    async def _logo(self, n):
        try:
            from winrt.windows.foundation import Size
            ref = n.app_info.display_info.get_logo(Size(64, 64))
            return await self._lire_pochette(ref)
        except Exception:
            return None

    async def _lire_notifications(self):
        resultat = {"etat": "absent", "liste": []}
        try:
            from winrt.windows.ui.notifications import KnownNotificationBindings, NotificationKinds
            ecouteur = self._ecouteur()
            acces = int(ecouteur.get_access_status())          # 1 = autorisé, 2 = refusé
            if acces == 0:
                try:
                    acces = int(await ecouteur.request_access_async())
                except Exception:
                    pass
            if acces != 1:
                resultat["etat"] = "refus"
            else:
                resultat["etat"] = "ok"
                liste = await ecouteur.get_notifications_async(NotificationKinds.TOAST)
                for n in liste:
                    d = self._decrire(n, KnownNotificationBindings)
                    if d is not None:
                        resultat["liste"].append(d)
                resultat["liste"].sort(key=lambda d: d["tri"], reverse=True)
        except ImportError:
            log.info("Notifications : paquets winrt absents (pip install winrt-Windows.UI.Notifications "
                     "winrt-Windows.UI.Notifications.Management winrt-Windows.ApplicationModel).")
        except Exception as e:
            log.info("Notifications : lecture impossible (%s).", e)
            resultat["etat"] = "refus"
        self.notifications = resultat
        self.notifications_changees.emit(resultat)

    # ------------------------------------------------------------------ fil WinRT (arrière-plan)
    def _fil_winrt(self):
        try:
            self._boucle = asyncio.new_event_loop()
            asyncio.set_event_loop(self._boucle)
            self._boucle.run_until_complete(self._preparer())
            self._boucle.run_forever()
        except Exception as e:
            log.warning("Musique / réseau indisponibles (%s).", e)

    async def _preparer(self):
        await self._preparer_musique()
        self._preparer_reseau()
        if getattr(self, "_veut_surveiller", False):
            asyncio.ensure_future(self._boucle_surveillance())

    # --- musique
    async def _preparer_musique(self):
        try:
            from winrt.windows.media.control import \
                GlobalSystemMediaTransportControlsSessionManager as Gestionnaire
        except ImportError:
            log.info("Musique : paquet winrt absent → mini-lecteur désactivé "
                     "(pip install winrt-Windows.Media.Control winrt-Windows.Storage.Streams).")
            return
        self._gestionnaire = await Gestionnaire.request_async()
        self._gestionnaire.add_current_session_changed(lambda *_: self._plus_tard(self._session_changee))
        self._abonnements = None
        await self._session_changee()

    def _plus_tard(self, coroutine):
        """Les événements Windows arrivent n'importe où : on les ramène dans notre boucle."""
        self._boucle.call_soon_threadsafe(lambda: asyncio.ensure_future(coroutine()))

    async def _session_changee(self):
        if self._session is not None and self._abonnements:
            try:
                self._session.remove_media_properties_changed(self._abonnements[0])
                self._session.remove_playback_info_changed(self._abonnements[1])
            except Exception:
                pass
        self._session = self._gestionnaire.get_current_session()
        self._abonnements = None
        if self._session is not None:
            self._abonnements = (
                self._session.add_media_properties_changed(lambda *_: self._plus_tard(self._lire_musique)),
                self._session.add_playback_info_changed(lambda *_: self._plus_tard(self._lire_musique)),
            )
        self._derniere_pochette = (None, None)
        await self._lire_musique()

    async def _lire_musique(self):
        s = self._session
        info = None
        try:
            if s is not None:
                props = await s.try_get_media_properties_async()
                lecture = s.get_playback_info()
                titre = (props.title or "").strip()
                if titre:
                    cle = (titre, props.artist)
                    pochette = self._derniere_pochette[1] if self._derniere_pochette[0] == cle else None
                    if pochette is None and props.thumbnail is not None:
                        pochette = await self._lire_pochette(props.thumbnail)
                        self._derniere_pochette = (cle, pochette)
                    info = {
                        "titre": titre,
                        "artiste": (props.artist or props.album_artist or "").strip(),
                        "en_lecture": int(lecture.playback_status) == 4,     # 4 = en lecture
                        "appli": s.source_app_user_model_id or "",
                        "pochette": pochette,          # octets d'image (jpg/png) ou None
                    }
        except Exception as e:
            log.info("Musique : lecture impossible (%s).", e)
        if info != self.musique:
            self.musique = info
            self.musique_changee.emit(info)

    async def _lire_pochette(self, reference):
        try:
            from winrt.windows.storage.streams import Buffer, InputStreamOptions
            flux = await reference.open_read_async()
            taille = int(flux.size)
            if not taille or taille > 8_000_000:
                return None
            tampon = Buffer(taille)
            await flux.read_async(tampon, taille, InputStreamOptions.READ_AHEAD)
            try:
                return bytes(memoryview(tampon))[:tampon.length]
            except TypeError:
                from winrt.windows.storage.streams import DataReader
                lecteur = DataReader.from_buffer(tampon)
                octets = bytearray(tampon.length)
                lecteur.read_bytes(octets)
                return bytes(octets)
        except Exception as e:
            log.info("Musique : pochette illisible (%s).", e)
            return None

    # --- réseau
    def _preparer_reseau(self):
        try:
            from winrt.windows.networking.connectivity import NetworkInformation
        except ImportError:
            log.info("Réseau : paquet winrt absent → icône réseau désactivée "
                     "(pip install winrt-Windows.Networking.Connectivity).")
            return
        self._NetworkInformation = NetworkInformation
        NetworkInformation.add_network_status_changed(
            lambda *_: self._boucle.call_soon_threadsafe(self._lire_reseau))
        self._lire_reseau()

    def _lire_reseau(self):
        info = {"type": "aucun", "barres": 0, "nom": "", "internet": False}
        try:
            profil = self._NetworkInformation.get_internet_connection_profile()
            if profil is not None:
                niveau = int(profil.get_network_connectivity_level())    # 3 = accès Internet
                info["internet"] = niveau == 3
                info["nom"] = profil.profile_name or ""
                if niveau >= 1:
                    if profil.is_wlan_connection_profile:
                        barres = profil.get_signal_bars()
                        info.update(type="wifi", barres=int(barres) if barres is not None else 3)
                    else:
                        info["type"] = "cable"
        except Exception as e:
            log.info("Réseau : lecture impossible (%s).", e)
        if info != self.reseau:
            self.reseau = info
            self.reseau_change.emit(info)

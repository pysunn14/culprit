from .pack import LoadedPack

PAGE_COLOR = "#120a0d"  # the page under the stage (web/style.css); an installed game opens on it
# The logo is the same for every pack (drawn by scripts/make_icons.py); only the name comes from the pack.
APP_ICONS = [
    {"src": "/icons/icon-192.png", "sizes": "192x192", "type": "image/png"},
    {"src": "/icons/icon-512.png", "sizes": "512x512", "type": "image/png"},
    {"src": "/icons/icon-512-maskable.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
]


class PackView:
    def __init__(self, pack: LoadedPack):
        self.pack = pack

    def presentation(self) -> dict:
        return {
            "game_title": self.pack.game_title(),
            "frame": self.pack.frame,
            "music": {scene: f"/music/{scene}" for scene in self.pack.music if self.pack.music_path(scene)},
            "title_screen": self._title_screen(),
            "card_back": self._card_back(),
            "card_front": self._card_front(),
            "game_box": self._game_box(),
        }

    def _portrait(self, person: str) -> dict:
        """Where the view fetches a person's portrait and how it was drawn, which decides how it is framed."""
        style = next(p.portrait_style for p in self.pack.people if p.id == person)
        return {"portrait": f"/portraits/{person}" if self.pack.portrait_path(person) else None, "portrait_style": style}

    def _person_view(self, person: str, role: str) -> dict:
        """A person at the table: the name, the role, the pictures and the profile the notebook shows."""
        profile = next(p.profile for p in self.pack.people if p.id == person)
        return {"name": self.pack.name("person", person), "role": role, **self._portrait(person),
                "art": f"/art/{person}" if self.pack.art_path(person) else None, "profile": profile.model_dump()}

    def _game_box(self) -> dict | None:
        """Where the view fetches the game box's lid and open box, and where the title is printed on the lid."""
        box = self.pack.game_box
        if box is None:
            return None
        return {"lid": "/box/lid", "base": "/box/base", "title": box.title.model_dump(mode="json")}

    def _title_screen(self) -> dict | None:
        """Where the view fetches the title pictures, with the clouds' drift and the window lights as the pack
        gives them (in dots of the picture)."""
        screen = self.pack.title_screen
        if screen is None:
            return None
        view = {"art": "/title/art",
                "logo": "/title/logo" if self.pack.title_logo_path() else None,
                "hero": "/title/hero" if self.pack.title_hero_path() else None,
                "flicker": screen.flicker,
                "clouds": [{"image": f"/title/clouds/{i}", **c.model_dump(exclude={"image"})}
                           for i, c in enumerate(screen.clouds)],
                "lights": [light.model_dump() for light in screen.lights]}
        if screen.notices:
            view["notices"] = list(screen.notices)
        return view

    def _card_back(self) -> str | None:
        """Where the view fetches the picture a pack prints on every card back; None where the pack keeps the
        cards' own back."""
        return "/card-back" if self.pack.card_back_path() else None

    def _card_front(self) -> dict | None:
        frame = self.pack.card_front
        return {"image": "/card-front", "slice": frame.slice} if frame else None

    def manifest(self) -> dict:
        """The web app manifest: added to a home screen, the game opens full screen under its title."""
        title = self.pack.game_title()
        return {"name": title, "short_name": title, "lang": "ko", "start_url": "/", "display": "standalone",
                "background_color": PAGE_COLOR, "theme_color": PAGE_COLOR, "icons": APP_ICONS}


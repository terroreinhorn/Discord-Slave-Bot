import asyncio
import glob
import os
import shlex
import stat
import sys
import tempfile
import time
import types
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)


def _install_offline_stubs() -> bool:
    """Installs lightweight shims for discord.py and yt_dlp when not installed in the test env."""
    if "discord" in sys.modules:
        return False
    try:
        import discord  # noqa: F401
        import yt_dlp  # noqa: F401

        return False
    except ImportError:
        pass

    discord_mod = types.ModuleType("discord")
    app_commands_mod = types.ModuleType("discord.app_commands")
    ext_mod = types.ModuleType("discord.ext")
    commands_mod = types.ModuleType("discord.ext.commands")
    ui_mod = types.ModuleType("discord.ui")
    abc_mod = types.ModuleType("discord.abc")

    class ClientException(Exception):
        pass

    class HTTPException(Exception):
        pass

    class Forbidden(HTTPException):
        pass

    class AllowedMentions:
        def __init__(self, everyone=True, users=True, roles=True):
            self.everyone = everyone
            self.users = users
            self.roles = roles

        @classmethod
        def none(cls):
            return cls(False, False, False)

        def __eq__(self, other):
            return isinstance(other, AllowedMentions) and (
                self.everyone,
                self.users,
                self.roles,
            ) == (other.everyone, other.users, other.roles)

    class Intents:
        def __init__(self):
            self.voice_states = False
            self.guilds = False
            self.messages = False
            self.message_content = False

        @classmethod
        def default(cls):
            return cls()

    class Color:
        @staticmethod
        def blurple():
            return 0x5865F2

        @staticmethod
        def green():
            return 0x57F287

        @staticmethod
        def gold():
            return 0xFEE75C

        @staticmethod
        def orange():
            return 0xE67E22

    class Embed:
        def __init__(self, title="", description="", color=0):
            self.title = title
            self.description = description
            self.color = color
            self.thumbnail = None
            self.footer = None

        def set_thumbnail(self, url=""):
            self.thumbnail = url

        def set_footer(self, text=""):
            self.footer = text

    class File:
        def __init__(self, fp, filename=""):
            self.fp = fp
            self.filename = filename

    class ActivityType:
        listening = "listening"

    class Activity:
        def __init__(self, type=None, name=""):
            self.type = type
            self.name = name

    class AudioSource:
        def is_opus(self):
            return False

        def read(self):
            return b""

        def cleanup(self):
            pass

    class FFmpegOpusAudio(AudioSource):
        def __init__(self, source, bitrate=128, before_options="", options=""):
            self.before_tokens = shlex.split(before_options) if before_options else []
            self.option_tokens = shlex.split(options) if options else []
            self.source = source
            self.bitrate = bitrate
            self._frames = [b"\xf8\xff\xfe"] * 30
            self.cleaned = False

        def is_opus(self):
            return True

        def read(self):
            if self.cleaned or not self._frames:
                return b""
            return self._frames.pop(0)

        def cleanup(self):
            self.cleaned = True

    class ButtonStyle:
        primary = 1
        secondary = 2
        success = 3
        danger = 4

    class Item:
        pass

    class Button(Item):
        def __init__(self, label=None, emoji=None, style=None, row=None):
            self.label = label
            self.emoji = emoji
            self.style = style
            self.row = row
            self.disabled = False
            self.callback = None

    class View:
        def __init__(self, timeout=180):
            self.timeout = timeout
            self.children = []
            for attr_name in dir(type(self)):
                val = getattr(type(self), attr_name, None)
                meta = getattr(val, "_btn_meta", None)
                if meta:
                    btn = Button(**meta)
                    setattr(self, attr_name, btn)
                    self.children.append(btn)

        def add_item(self, item):
            self.children.append(item)

    def ui_button(**kwargs):
        def deco(fn):
            fn._btn_meta = kwargs
            return fn

        return deco

    ui_mod.View = View
    ui_mod.Button = Button
    ui_mod.Item = Item
    ui_mod.button = ui_button

    class AppCommandError(Exception):
        pass

    class CheckFailure(AppCommandError):
        pass

    class NoPrivateMessage(CheckFailure):
        pass

    class MissingPermissions(CheckFailure):
        pass

    class BotMissingPermissions(CheckFailure):
        pass

    class Choice:
        def __init__(self, name, value):
            self.name = name
            self.value = value

        def __class_getitem__(cls, _item):
            return cls

    class Command:
        def __init__(self, name, description="", callback=None, guild_only=False):
            self.name = name
            self.qualified_name = name
            self.description = description
            self.callback = callback
            self.guild_only = guild_only

        def autocomplete(self, _param):
            def deco(fn):
                return fn

            return deco

    class Group:
        def __init__(self, name="", description="", guild_only=False):
            self.name = name
            self.description = description
            self.guild_only = guild_only
            self._children = {}

        @property
        def commands(self):
            return list(self._children.values())

        def add_command(self, command, *, override=False):
            if command.name in self._children and not override:
                raise ValueError("Duplicate command")
            self._children[command.name] = command

        def command(self, name="", description=""):
            def deco(fn):
                cmd = Command(
                    name=name or fn.__name__,
                    description=description,
                    callback=fn,
                    guild_only=self.guild_only,
                )
                self.add_command(cmd)
                return cmd

            return deco

    class CommandTree:
        def __init__(self):
            self._global = {}
            self._guilds = {}
            self._error_handler = None

        def add_command(self, command, *, guild=None, override=False):
            target = self._global if guild is None else self._guilds.setdefault(guild.id, {})
            target[command.name] = command

        def get_command(self, name, *, guild=None):
            target = self._global if guild is None else self._guilds.get(guild.id, {})
            return target.get(name)

        def get_commands(self, *, guild=None):
            target = self._global if guild is None else self._guilds.get(guild.id, {})
            return list(target.values())

        def copy_global_to(self, *, guild):
            self._guilds[guild.id] = dict(self._global)

        def clear_commands(self, *, guild):
            if guild is None:
                self._global.clear()
            else:
                self._guilds[guild.id] = {}

        async def sync(self, *, guild=None):
            return self.get_commands(guild=guild)

        def command(self, name="", description=""):
            def deco(fn):
                guild_only = getattr(fn, "__discord_app_commands_guild_only__", False)
                cmd = Command(
                    name=name or fn.__name__,
                    description=description,
                    callback=fn,
                    guild_only=guild_only,
                )
                self.add_command(cmd, override=True)
                return cmd

            return deco

        def error(self, fn):
            self._error_handler = fn
            return fn

    def guild_only():
        def deco(obj):
            if isinstance(obj, Command):
                obj.guild_only = True
            else:
                obj.__discord_app_commands_guild_only__ = True
            return obj

        return deco

    def describe(**_kwargs):
        return lambda obj: obj

    def autocomplete(**_kwargs):
        return lambda obj: obj

    def choices(**_kwargs):
        return lambda obj: obj

    app_commands_mod.Group = Group
    app_commands_mod.Command = Command
    app_commands_mod.Choice = Choice
    app_commands_mod.AppCommandError = AppCommandError
    app_commands_mod.CheckFailure = CheckFailure
    app_commands_mod.NoPrivateMessage = NoPrivateMessage
    app_commands_mod.MissingPermissions = MissingPermissions
    app_commands_mod.BotMissingPermissions = BotMissingPermissions
    app_commands_mod.guild_only = guild_only
    app_commands_mod.describe = describe
    app_commands_mod.autocomplete = autocomplete
    app_commands_mod.choices = choices

    class Bot:
        def __init__(
            self,
            command_prefix="!",
            intents=None,
            help_command=None,
            allowed_mentions=None,
        ):
            self.command_prefix = command_prefix
            self.intents = intents
            self.allowed_mentions = allowed_mentions
            self.tree = CommandTree()
            self._connection = SimpleNamespace(user=None)
            self._guilds = []
            self.loop = None
            self.closed = False

        @property
        def user(self):
            return self._connection.user

        @property
        def guilds(self):
            return self._guilds

        def event(self, fn):
            setattr(self, fn.__name__, fn)
            return fn

        async def change_presence(self, activity=None):
            pass

        async def close(self):
            self.closed = True

    commands_mod.Bot = Bot

    class Member:
        def __init__(self, id=1, display_name="User", voice=None, bot=False):
            self.id = id
            self.display_name = display_name
            self.voice = voice
            self.bot = bot

    class User:
        pass

    class Guild:
        pass

    class VoiceClient:
        pass

    class VoiceChannel:
        pass

    class StageChannel:
        pass

    class VoiceState:
        pass

    class Message:
        pass

    class Interaction:
        pass

    class Messageable:
        pass

    abc_mod.Messageable = Messageable

    discord_mod.ClientException = ClientException
    discord_mod.HTTPException = HTTPException
    discord_mod.Forbidden = Forbidden
    discord_mod.AllowedMentions = AllowedMentions
    discord_mod.Intents = Intents
    discord_mod.Color = Color
    discord_mod.Embed = Embed
    discord_mod.File = File
    discord_mod.ActivityType = ActivityType
    discord_mod.Activity = Activity
    discord_mod.AudioSource = AudioSource
    discord_mod.FFmpegOpusAudio = FFmpegOpusAudio
    discord_mod.ButtonStyle = ButtonStyle
    discord_mod.Member = Member
    discord_mod.User = User
    discord_mod.Guild = Guild
    discord_mod.VoiceClient = VoiceClient
    discord_mod.VoiceChannel = VoiceChannel
    discord_mod.StageChannel = StageChannel
    discord_mod.VoiceState = VoiceState
    discord_mod.Message = Message
    discord_mod.Interaction = Interaction
    discord_mod.ui = ui_mod
    discord_mod.abc = abc_mod
    discord_mod.app_commands = app_commands_mod
    discord_mod.ext = ext_mod
    ext_mod.commands = commands_mod

    yt_dlp_mod = types.ModuleType("yt_dlp")

    class DummyYoutubeDL:
        def __init__(self, opts=None):
            self.opts = opts or {}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def extract_info(self, url, download=False):
            return None

    yt_dlp_mod.YoutubeDL = DummyYoutubeDL

    sys.modules["discord"] = discord_mod
    sys.modules["discord.app_commands"] = app_commands_mod
    sys.modules["discord.ext"] = ext_mod
    sys.modules["discord.ext.commands"] = commands_mod
    sys.modules["discord.ui"] = ui_mod
    sys.modules["discord.abc"] = abc_mod
    sys.modules["yt_dlp"] = yt_dlp_mod
    return True


_install_offline_stubs()

import discord  # noqa: E402

import slave_bot  # noqa: E402


class FakeVoiceClient:
    def __init__(self, channel=None):
        self.channel = channel or SimpleNamespace(id=100, name="Music", members=[])
        self._connected = True
        self._playing = False
        self._paused = False
        self.source = None
        self.after_cb = None
        self.play_calls = 0

    def is_connected(self):
        return self._connected

    def is_playing(self):
        return self._playing

    def is_paused(self):
        return self._paused

    def play(self, source, after=None):
        if self._playing or self._paused:
            raise discord.ClientException("Already playing audio.")
        self.play_calls += 1
        self.source = source
        self.after_cb = after
        self._playing = True

    def stop(self):
        was_active = self._playing or self._paused
        src = self.source
        cb = self.after_cb
        self._playing = False
        self._paused = False
        self.source = None
        self.after_cb = None
        if src:
            src.cleanup()
        if was_active and cb:
            cb(None)

    def pause(self):
        if self._playing:
            self._playing = False
            self._paused = True

    def resume(self):
        if self._paused:
            self._paused = False
            self._playing = True

    async def disconnect(self):
        self._connected = False
        self._playing = False
        self._paused = False


class FakeSource(slave_bot.BufferedOpusSource):
    def __init__(self, local_file=None):
        self.local_file = local_file
        self.keep_local_file = False
        self.cleaned = False

    def cleanup(self):
        self.cleaned = True
        if not self.keep_local_file and self.local_file and os.path.exists(self.local_file):
            os.remove(self.local_file)


def test_static_invariants_and_token_config():
    assert slave_bot.BOT_VERSION == "v2.2.2"
    assert not hasattr(slave_bot, "DISCORD_TOKEN"), "Inline DISCORD_TOKEN constant should be removed"
    assert slave_bot.bot.allowed_mentions == discord.AllowedMentions.none()
    assert slave_bot.slave_group.guild_only is True
    assert len(slave_bot.slave_group.commands) == 25
    for name in ("play", "skip", "playlist", "np"):
        cmd = slave_bot.bot.tree.get_command(name)
        assert cmd is not None
        assert cmd.guild_only is True
    assert slave_bot.bot.tree._error_handler is slave_bot.on_app_command_error
    cache_mode = stat.S_IMODE(os.stat(slave_bot.TEMP_CACHE_DIR).st_mode)
    assert cache_mode == 0o700


def test_on_ready_reconnect_and_guild_join():
    async def _run():
        test_bot = slave_bot.SlaveBot()
        for cmd in slave_bot.bot.tree.get_commands(guild=None):
            test_bot.tree.add_command(cmd, override=True)

        g1 = SimpleNamespace(id=111, name="GuildOne", get_channel=lambda _cid: None)
        g2 = SimpleNamespace(id=222, name="GuildTwo", get_channel=lambda _cid: None)
        sync_calls = []

        async def fake_sync(guild=None):
            cmds = test_bot.tree.get_commands(guild=guild)
            sync_calls.append((guild.id if guild else None, [c.name for c in cmds]))
            return []

        test_bot._connection.user = SimpleNamespace(id=999, name="slave")
        test_bot._guilds = [g1]
        with patch.object(test_bot.tree, "sync", side_effect=fake_sync):
            await test_bot.on_ready()
            assert len(sync_calls) == 2
            assert sync_calls[0][0] == 111
            assert set(sync_calls[0][1]) == {"slave", "play", "skip", "playlist", "np"}
            assert sync_calls[1] == (None, [])
            assert {c.name for c in test_bot.tree.get_commands(guild=None)} == {
                "slave",
                "play",
                "skip",
                "playlist",
                "np",
            }

            # Reconnect must not re-sync or wipe commands
            await test_bot.on_ready()
            assert len(sync_calls) == 2

            # Newly joined guild gets full command set
            await test_bot.on_guild_join(g2)
            assert len(sync_calls) == 3
            assert sync_calls[2][0] == 222
            assert set(sync_calls[2][1]) == {"slave", "play", "skip", "playlist", "np"}

    asyncio.run(_run())


def test_playback_state_machine_and_graceful_shutdown():
    async def _run():
        orig_data_path = slave_bot.DATA_FILE_PATH
        with tempfile.TemporaryDirectory() as tmpdir:
            slave_bot.DATA_FILE_PATH = os.path.join(tmpdir, "slave_data.json")
            slave_bot._PERSISTENT_DATA_CACHE = None
            try:
                test_bot = slave_bot.SlaveBot()
                test_bot.loop = asyncio.get_running_loop()
                test_bot.update_presence_status = AsyncMock()
                test_bot.send_single_np_card = AsyncMock()
                test_bot.trigger_pre_resolve = MagicMock()

                gid = 5001
                state = test_bot.get_guild_state(gid)
                vc = FakeVoiceClient()
                state.voice_client = vc
                state.text_channel = SimpleNamespace(id=9001, send=AsyncMock())

                with tempfile.NamedTemporaryFile(dir=slave_bot.TEMP_CACHE_DIR, suffix=".opus", delete=False) as tf:
                    tf.write(b"fake-opus")
                    local_a = tf.name

                track_a = {"url": "https://music.youtube.com/watch?v=aaaaaaaaaaa", "title": "Artist - Track A", "duration": 180}
                track_b = {"url": "https://music.youtube.com/watch?v=bbbbbbbbbbb", "title": "Artist - Track B", "duration": 200}

                resolve_calls = []

                async def fake_resolve(item):
                    resolve_calls.append(item["title"])
                    await asyncio.sleep(0.03)
                    lf = local_a if "Track A" in item["title"] else None
                    return {
                        "url": item["url"],
                        "stream_url": lf or "https://example.com/b.opus",
                        "http_headers": {},
                        "local_file": lf,
                        "title": item["title"],
                        "artist": "Artist",
                        "track_name": item["title"],
                        "webpage_url": item["url"],
                        "video_id": "aaaaaaaaaaa",
                        "duration": item["duration"],
                        "is_live": False,
                        "thumbnail": "",
                        "requester": "Tester",
                        "source": "YouTube Music",
                    }

                async def fake_build(stream_url, volume, voice_client, seek_seconds=0, http_headers=None, local_file=None, normalize_audio=False):
                    return FakeSource(local_file=local_file)

                with patch.object(slave_bot, "resolve_stream", side_effect=fake_resolve), \
                     patch.object(slave_bot, "build_audio_source", side_effect=fake_build):
                    # Idle stop_and_cleanup does not wedge next session
                    await test_bot.stop_and_cleanup(gid, clear_session=True)
                    state.voice_client = vc
                    vc._connected = True

                    # Concurrent play_next -> single play(), Track B intact
                    state.queue.append(dict(track_a))
                    state.queue.append(dict(track_b))
                    await asyncio.gather(test_bot.play_next(gid), test_bot.play_next(gid))
                    assert vc.play_calls == 1
                    assert state.current["title"] == "Artist - Track A"
                    assert len(state.queue) == 1

                    # seek_seconds=0 restarts Track A reusing local_file
                    prev_resolves = len(resolve_calls)
                    await test_bot.play_next(gid, seek_seconds=0)
                    await asyncio.sleep(0.03)
                    assert state.current["title"] == "Artist - Track A"
                    assert len(resolve_calls) == prev_resolves
                    assert os.path.exists(local_a)

                    # Live volume/norm re-seek applies immediately on local_file
                    state.volume = 1.2
                    applied = await test_bot.apply_live_audio_setting(gid)
                    assert applied is True
                    assert state.current["title"] == "Artist - Track A"
                    assert os.path.exists(local_a)

                    # Track loop natural finish reuses local_file
                    state.loop_mode = "track"
                    vc.source.keep_local_file = True
                    state.started_at = time.monotonic() - 30.0
                    vc.stop()
                    await asyncio.sleep(0.08)
                    assert state.current["title"] == "Artist - Track A"
                    assert len(resolve_calls) == prev_resolves

                    # Explicit skip during track loop advances to Track B & deletes local_a
                    state.user_skipped = True
                    vc.source.keep_local_file = False
                    vc.stop()
                    await asyncio.sleep(0.12)
                    assert state.current["title"] == "Artist - Track B"
                    assert not os.path.exists(local_a)

                    # Short track (< 8s expected duration) ending in < 4s does NOT increment consecutive_failures
                    state.consecutive_failures = 0
                    await test_bot._handle_track_finished(
                        gid, state.playback_generation, None, time.monotonic() - 1.5, False, expected_duration=3
                    )
                    assert state.consecutive_failures == 0

                    # Graceful shutdown cleans up active guilds & closes bot
                    state.voice_client = vc
                    vc._connected = True
                    state.queue.append(dict(track_b))
                    await test_bot.close()
                    assert test_bot.closed is True
                    assert state.voice_client is None
                    assert len(state.queue) == 0
            finally:
                slave_bot.DATA_FILE_PATH = orig_data_path
                slave_bot._PERSISTENT_DATA_CACHE = None
                slave_bot._PERSISTENT_DATA_LOADED_PATH = None

    asyncio.run(_run())


def test_security_validation_and_soundcloud_sets():
    async def _run():
        for bad_url in (
            "http://127.0.0.1:8080/admin",
            "http://192.168.1.1/status",
            "http://169.254.169.254/latest/meta-data/",
            "file:///etc/passwd",
            "https://evil.example/?spotify.link=1",
        ):
            try:
                await slave_bot.extract_entries(bad_url)
                raise AssertionError(f"Expected UnsupportedUrlError for {bad_url}")
            except slave_bot.UnsupportedUrlError:
                pass

        # SoundCloud /sets/ triggers playlist mode
        captured_opts = {}

        class CapturingYDL:
            def __init__(self, opts):
                captured_opts.update(opts)

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def extract_info(self, url, download=False):
                return {"entries": [{"url": "https://soundcloud.com/a/t1", "title": "T1", "uploader": "A", "duration": 60}]}

        with patch.object(slave_bot.yt_dlp, "YoutubeDL", CapturingYDL):
            entries, _ = await slave_bot.extract_entries("https://soundcloud.com/artist/sets/my-playlist")
            assert len(entries) == 1
            assert captured_opts.get("extract_flat") == "in_playlist"

    asyncio.run(_run())

    # FFmpeg shlex quoting blocks flag injection
    evil_headers = {
        "User-Agent": 'Mozilla/5.0 " -i /etc/passwd \\',
        "Referer": "https://youtube.com/\r\nX-Injected: yes\\",
        'Bad"Key': "injected",
        "X-Good-Header": "ok'value\"",
    }
    before = slave_bot._build_ffmpeg_before_options(
        "https://rr1.googlevideo.com/videoplayback", evil_headers, seek_seconds=12
    )
    tokens = shlex.split(before)
    assert "-i" not in tokens
    assert "/etc/passwd" not in tokens

    # Livestream local-download filter
    assert slave_bot._reject_live_stream_filter({"is_live": True}) is not None
    assert slave_bot._reject_live_stream_filter({"live_status": "is_live"}) is not None
    assert slave_bot._reject_live_stream_filter({"is_live": False}) is None

    # Seek timestamp & text prefix & playlist name validation
    assert slave_bot.parse_seek_timestamp("0:00") == 0
    assert slave_bot.parse_seek_timestamp("1:30") == 90
    assert slave_bot.parse_seek_timestamp("-1:30") is None
    assert slave_bot.parse_seek_timestamp("abc") is None
    assert slave_bot._TEXT_PREFIX_RE.match("!slave play daft punk") is not None
    assert slave_bot._TEXT_PREFIX_RE.match("/slavery") is None
    assert slave_bot._PLAYLIST_NAME_RE.fullmatch("chill vibes_2026") is not None
    assert slave_bot._PLAYLIST_NAME_RE.fullmatch("@everyone") is None


def test_likes_toggle_queue_cap_embed_truncation_and_storage():
    async def _run():
        orig_path = slave_bot.DATA_FILE_PATH
        with tempfile.TemporaryDirectory() as tmpdir:
            test_path = os.path.join(tmpdir, "slave_data.json")
            slave_bot.DATA_FILE_PATH = test_path
            slave_bot._PERSISTENT_DATA_CACHE = None
            try:
                # Corrupt JSON backup
                with open(test_path, "w", encoding="utf-8") as f:
                    f.write("{corrupt!!")
                data = slave_bot._load_persistent_data()
                assert data == {"playlists": {}, "likes": {}, "sessions": {}}
                assert len(glob.glob(test_path + ".corrupt.*")) == 1

                # Like / Unlike toggle
                track = {"url": "https://music.youtube.com/watch?v=aaaaaaaaaaa", "title": "Daft Punk - Voyager", "duration": 227}
                liked, msg1 = slave_bot.toggle_liked_track_for_user(42, track)
                assert liked is True and "Saved" in msg1
                liked2, msg2 = slave_bot.toggle_liked_track_for_user(42, track)
                assert liked2 is False and "Removed" in msg2

                # Queue cap enforcement
                st = slave_bot.GuildMusicState()
                added, skipped = slave_bot.enqueue_tracks_capped(
                    st, [{"title": f"Track {i}"} for i in range(slave_bot.MAX_QUEUE_SIZE + 25)]
                )
                assert added == slave_bot.MAX_QUEUE_SIZE
                assert skipped == 25
                assert len(st.queue) == slave_bot.MAX_QUEUE_SIZE

                # Saved playlists embed truncation stays safely under Discord's 4096-char limit
                huge_pl = {f"playlist_name_number_{i:03d}_extra_padding": [{"title": "x"}] for i in range(200)}
                emb = slave_bot.build_saved_playlists_embed(huge_pl)
                assert len(emb.description) <= 4096
                assert "more playlist(s)" in emb.description

                # BaseSafeView timeout disables buttons & edits message; NowPlayingControlView has no timeout
                np_view = slave_bot.NowPlayingControlView(slave_bot.bot, 123)
                assert np_view.timeout is None
                pg_view = slave_bot.PlaylistPaginatorView(st, initial_page=1)
                pg_view.message = SimpleNamespace(edit=AsyncMock())
                await pg_view.on_timeout()
                assert all(c.disabled for c in pg_view.children)
                pg_view.message.edit.assert_awaited_once()
            finally:
                slave_bot.DATA_FILE_PATH = orig_path
                slave_bot._PERSISTENT_DATA_CACHE = None
                slave_bot._PERSISTENT_DATA_LOADED_PATH = None

    asyncio.run(_run())


def test_buffered_opus_source_lifecycle():
    async def _run():
        with tempfile.NamedTemporaryFile(dir=slave_bot.TEMP_CACHE_DIR, suffix=".opus", delete=False) as tf:
            tf.write(b"dummy")
            audio_path = tf.name
        try:
            src = await slave_bot.build_audio_source(
                audio_path,
                volume=0.8,
                voice_client=None,
                seek_seconds=0,
                local_file=audio_path,
                normalize_audio=True,
            )
            frame = src.read()
            assert frame and len(frame) > 0
            src.cleanup()
            assert not src._thread.is_alive()
            assert not os.path.exists(audio_path)
        finally:
            if os.path.exists(audio_path):
                os.remove(audio_path)

    asyncio.run(_run())

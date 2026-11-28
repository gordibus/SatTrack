"""Tests unitaires pour le backend Bresser EXOS-II.

Valide : construction des trames binaires, conversion AZ/EL <-> AR/Dec,
et la logique de commande du backend (sans materiel).
"""

import datetime
import struct

import pytest

from satrx.tracking.passes import TrajectoryPoint
from satrx.antenna.exos2_backend import (
    BAUD_RATE,
    ExosIIBackend,
    _FRAME_HEADER,
    _CMD_GOTO,
    _CMD_STOP,
    _CMD_PARK,
    _CMD_POSITION_REPORT,
    _FRAME_SIZE,
    avoid_lower_meridian_crossing,
    azel_to_hour_angle,
    azel_to_radec,
    build_goto_frame,
    build_park_frame,
    build_set_date_time_frame,
    build_set_site_location_frame,
    build_stop_frame,
    parse_position_frame,
    radec_to_azel,
)

# Coordonnees de reference : Paris (Saint-Denis)
LAT = 48.9101
LON = 2.2549

# Heure UTC fixe pour reproductibilite des tests
UTC_REF = datetime.datetime(2026, 9, 23, 12, 0, 0)


class TestAzelToHourAngle:

    def test_nord_sous_le_pole_vaut_moins_12h(self) -> None:
        assert azel_to_hour_angle(0.0, 20.0, LAT) == pytest.approx(-12.0)

    def test_cote_est_negatif_cote_ouest_positif(self) -> None:
        assert -12.0 < azel_to_hour_angle(30.0, 20.0, LAT) < -6.0
        assert 6.0 < azel_to_hour_angle(330.0, 20.0, LAT) < 12.0

    def test_sud_vaut_zero(self) -> None:
        assert azel_to_hour_angle(180.0, 40.0, LAT) == pytest.approx(0.0, abs=1e-9)

    def test_coherent_avec_azel_to_radec(self) -> None:
        ra, _ = azel_to_radec(250.0, 35.0, LAT, LON, UTC_REF)
        lst = (ra + azel_to_hour_angle(250.0, 35.0, LAT)) % 24.0
        ra2, _ = azel_to_radec(10.0, 60.0, LAT, LON, UTC_REF)
        assert (ra2 + azel_to_hour_angle(10.0, 60.0, LAT)) % 24.0 == pytest.approx(lst, abs=1e-6)


class TestAvoidLowerMeridianCrossing:

    @staticmethod
    def _track(points: list[tuple[float, float]]) -> list[TrajectoryPoint]:
        return [TrajectoryPoint(10.0 * i, el, az) for i, (az, el) in enumerate(points)]

    def test_passage_sans_franchissement_inchange(self) -> None:
        track = self._track([(100.0, 10.0), (140.0, 50.0), (180.0, 70.0), (220.0, 40.0)])
        adapted, crossing = avoid_lower_meridian_crossing(track, LAT)
        assert crossing is None
        assert adapted == track

    def test_franchissement_garde_la_partie_la_plus_longue(self) -> None:
        # 2 points a l'ouest du nord, puis 4 a l'est : la partie est est suivie.
        track = self._track([(340.0, 15.0), (350.0, 20.0), (10.0, 25.0),
                             (20.0, 30.0), (30.0, 25.0), (40.0, 20.0)])
        adapted, crossing = avoid_lower_meridian_crossing(track, LAT)
        assert crossing == pytest.approx(20.0)
        assert [p.azimuth_deg for p in adapted] == [10.0, 10.0, 10.0, 20.0, 30.0, 40.0]
        assert [p.seconds_from_start for p in adapted] == [p.seconds_from_start for p in track]

    def test_aucun_saut_d_angle_horaire_apres_adaptation(self) -> None:
        track = self._track([(330.0, 10.0), (345.0, 15.0), (355.0, 20.0), (5.0, 20.0), (15.0, 15.0)])
        adapted, _ = avoid_lower_meridian_crossing(track, LAT)
        has = [azel_to_hour_angle(p.azimuth_deg, p.elevation_deg, LAT) for p in adapted]
        assert all(abs(b - a) < 12.0 for a, b in zip(has, has[1:]))

    def test_passage_au_dessus_du_pole_non_concerne(self) -> None:
        # Le nord au-dessus du pole (EL > latitude) n'est pas la ligne interdite.
        track = self._track([(340.0, 60.0), (0.0, 70.0), (20.0, 60.0)])
        _, crossing = avoid_lower_meridian_crossing(track, LAT)
        assert crossing is None


class TestBuildSetSiteLocationFrame:

    def test_longitude_puis_latitude(self) -> None:
        frame = build_set_site_location_frame(LAT, LON)
        assert len(frame) == _FRAME_SIZE
        assert frame[:4] == _FRAME_HEADER
        assert frame[4] == 0x25
        lon_decoded, lat_decoded = struct.unpack_from("<ff", frame, offset=5)
        assert abs(lon_decoded - LON) < 1e-4
        assert abs(lat_decoded - LAT) < 1e-4

    def test_latitude_hors_plage_leve_valueerror(self) -> None:
        with pytest.raises(ValueError):
            build_set_site_location_frame(91.0, 0.0)

    def test_longitude_hors_plage_leve_valueerror(self) -> None:
        with pytest.raises(ValueError):
            build_set_site_location_frame(0.0, 181.0)


class TestBuildSetDateTimeFrame:

    def test_heure_locale_et_offset_standard(self) -> None:
        # Heure murale d'ete en France : on envoie l'offset standard (+1), pas +2.
        frame = build_set_date_time_frame(datetime.datetime(2026, 10, 5, 1, 10, 41), 1)
        assert len(frame) == _FRAME_SIZE
        assert frame[:4] == _FRAME_HEADER
        assert list(frame[4:]) == [0x26, 20, 26, 10, 5, 1, 10, 41, 13]

    def test_offset_negatif(self) -> None:
        frame = build_set_date_time_frame(datetime.datetime(2026, 1, 2, 3, 4, 5), -5)
        assert frame[12] == 7

    def test_offset_hors_plage_leve_valueerror(self) -> None:
        with pytest.raises(ValueError):
            build_set_date_time_frame(datetime.datetime(2026, 10, 5, 1, 10, 41), 15)


class TestBuildGoToFrame:

    def test_structure_13_octets(self) -> None:
        frame = build_goto_frame(6.5, 30.0)
        assert len(frame) == _FRAME_SIZE

    def test_header_correct(self) -> None:
        frame = build_goto_frame(6.5, 30.0)
        assert frame[:4] == _FRAME_HEADER

    def test_commande_id_goto(self) -> None:
        frame = build_goto_frame(6.5, 30.0)
        assert frame[4] == _CMD_GOTO

    def test_payload_floats_little_endian(self) -> None:
        ra, dec = 6.5, 30.0
        frame = build_goto_frame(ra, dec)
        ra_decoded, dec_decoded = struct.unpack_from("<ff", frame, offset=5)
        assert abs(ra_decoded - ra) < 1e-5
        assert abs(dec_decoded - dec) < 1e-5

    def test_ra_hors_plage_leve_valueerror(self) -> None:
        with pytest.raises(ValueError):
            build_goto_frame(24.1, 0.0)

    def test_dec_hors_plage_leve_valueerror(self) -> None:
        with pytest.raises(ValueError):
            build_goto_frame(12.0, 91.0)

    def test_ra_negatif_leve_valueerror(self) -> None:
        with pytest.raises(ValueError):
            build_goto_frame(-1.0, 0.0)


class TestBuildControlFrames:

    def test_stop_frame_taille(self) -> None:
        assert len(build_stop_frame()) == _FRAME_SIZE

    def test_stop_frame_commande(self) -> None:
        assert build_stop_frame()[4] == _CMD_STOP

    def test_park_frame_commande(self) -> None:
        assert build_park_frame()[4] == _CMD_PARK

    def test_stop_payload_zeros(self) -> None:
        assert build_stop_frame()[5:] == bytes(8)

    def test_park_payload_zeros(self) -> None:
        assert build_park_frame()[5:] == bytes(8)


class TestParsePositionFrame:

    def _make_position_frame(self, ra: float, dec: float) -> bytes:
        payload = struct.pack("<ff", ra, dec)
        return _FRAME_HEADER + bytes([_CMD_POSITION_REPORT]) + payload

    def test_decode_nominal(self) -> None:
        frame = self._make_position_frame(6.5, 30.0)
        ra, dec = parse_position_frame(frame)
        assert abs(ra - 6.5) < 1e-5
        assert abs(dec - 30.0) < 1e-5

    def test_trame_trop_courte(self) -> None:
        with pytest.raises(ValueError):
            parse_position_frame(bytes(10))

    def test_header_invalide(self) -> None:
        frame = bytes([0x00, 0x00, 0x00, 0x00]) + bytes(9)
        with pytest.raises(ValueError, match="Header invalide"):
            parse_position_frame(frame)

    def test_commande_inattendue(self) -> None:
        frame = _FRAME_HEADER + bytes([0x23]) + bytes(8)
        with pytest.raises(ValueError, match="Commande inattendue"):
            parse_position_frame(frame)


class TestAzelToRadec:

    def test_zenit_donne_dec_egale_latitude(self) -> None:
        """Au zenith (EL=90), la declinaison doit etre egale a la latitude."""
        ra, dec = azel_to_radec(0.0, 90.0, LAT, LON, UTC_REF)
        assert abs(dec - LAT) < 0.1

    def test_el_hors_plage_leve_valueerror(self) -> None:
        with pytest.raises(ValueError):
            azel_to_radec(0.0, 95.0, LAT, LON, UTC_REF)

    def test_ra_dans_plage_valide(self) -> None:
        ra, dec = azel_to_radec(180.0, 45.0, LAT, LON, UTC_REF)
        assert 0.0 <= ra < 24.0

    def test_dec_dans_plage_valide(self) -> None:
        ra, dec = azel_to_radec(90.0, 30.0, LAT, LON, UTC_REF)
        assert -90.0 <= dec <= 90.0


class TestRadecToAzel:

    def test_aller_retour_azel_radec(self) -> None:
        """AZ/EL -> AR/Dec -> AZ/EL doit conserver les coordonnees (meme temps UTC)."""
        az_in, el_in = 135.0, 45.0
        ra, dec = azel_to_radec(az_in, el_in, LAT, LON, UTC_REF)
        # La conversion retour doit utiliser le meme instant UTC pour que le TSL
        # soit identique et que le round-trip soit exact.
        az_out, el_out = radec_to_azel(ra, dec, LAT, LON, UTC_REF)
        assert abs(az_out - az_in) < 0.01
        assert abs(el_out - el_in) < 0.01

    def test_az_toujours_positif(self) -> None:
        ra, dec = azel_to_radec(270.0, 20.0, LAT, LON, UTC_REF)
        az, el = radec_to_azel(ra, dec, LAT, LON, UTC_REF)
        assert az >= 0.0


class TestExosIIBackendSansHardware:
    """Tests de la logique de commande sans port serie reel.

    Utilise un faux objet serie qui capture les octets ecrits.
    """

    class _FakeSerial:
        def __init__(self) -> None:
            self.written: list[bytes] = []
            self.is_open: bool = True
            self._read_buf: bytes = bytes()

        def write(self, data: bytes) -> None:
            self.written.append(data)

        def read(self, n: int) -> bytes:
            chunk = self._read_buf[:n]
            self._read_buf = self._read_buf[n:]
            return chunk

        def close(self) -> None:
            self.is_open = False

        def reset_input_buffer(self) -> None:
            pass

        def flush(self) -> None:
            pass

    def _make_backend(self) -> tuple["TestExosIIBackendSansHardware._FakeSerial", ExosIIBackend]:
        backend = ExosIIBackend("/dev/ttyUSB0", LAT, LON)
        fake = self._FakeSerial()
        backend._serial = fake
        return fake, backend

    def test_stop_envoie_trame_stop(self) -> None:
        fake, backend = self._make_backend()
        result = backend.send_command("STOP")
        assert result == "OK"
        assert len(fake.written) == 1
        assert fake.written[0][4] == _CMD_STOP

    def test_park_envoie_trame_park(self) -> None:
        fake, backend = self._make_backend()
        result = backend.send_command("PARK")
        assert result == "OK"
        assert fake.written[0][4] == _CMD_PARK

    def test_azel_envoie_trame_goto(self) -> None:
        fake, backend = self._make_backend()
        result = backend.send_command("AZ135.0 EL45.0")
        assert result == "OK"
        assert len(fake.written) == 1
        assert fake.written[0][4] == _CMD_GOTO
        assert len(fake.written[0]) == _FRAME_SIZE

    def test_commande_inconnue_retourne_error(self) -> None:
        _, backend = self._make_backend()
        result = backend.send_command("XYZZY")
        assert result.startswith("ERROR")

    def test_non_connecte_retourne_error(self) -> None:
        backend = ExosIIBackend("/dev/ttyUSB0", LAT, LON)
        result = backend.send_command("AZ90.0 EL30.0")
        assert result.startswith("ERROR")

    def test_get_position_parse_trame_position(self) -> None:
        fake, backend = self._make_backend()
        ra, dec = 6.5, 30.0
        payload = struct.pack("<ff", ra, dec)
        fake._read_buf = _FRAME_HEADER + bytes([_CMD_POSITION_REPORT]) + payload

        result = backend.get_position()
        assert result.startswith("AZ")
        assert "EL" in result

    def test_get_position_timeout_retourne_error(self) -> None:
        fake, backend = self._make_backend()
        fake._read_buf = bytes()
        result = backend.get_position()
        assert result.startswith("ERROR")

    def test_interop_send_command_puis_parse_goto(self) -> None:
        """La trame ecrite par send_command doit etre une trame GOTO valide."""
        fake, backend = self._make_backend()
        backend.send_command("AZ200.0 EL35.0")
        frame = fake.written[0]
        assert frame[:4] == _FRAME_HEADER
        assert frame[4] == _CMD_GOTO
        ra, dec = struct.unpack_from("<ff", frame, offset=5)
        assert 0.0 <= ra < 24.0
        assert -90.0 <= dec <= 90.0

    def test_park_at_goto_puis_stop_quand_cible_atteinte(self) -> None:
        fake, backend = self._make_backend()

        class _Echo(self._FakeSerial):
            """Rapporte comme position la cible du dernier GOTO recu."""

            def read(self, n: int) -> bytes:
                goto = next(f for f in reversed(self.written) if f[4] == _CMD_GOTO)
                return _FRAME_HEADER + bytes([_CMD_POSITION_REPORT]) + goto[5:]

        echo = _Echo()
        backend._serial = echo
        assert backend.park_at(135.0, 45.0, timeout_s=2.0) == "OK"
        assert [f[4] for f in echo.written] == [_CMD_GOTO, _CMD_STOP]

    def test_park_at_timeout_envoie_quand_meme_stop(self) -> None:
        fake, backend = self._make_backend()
        result = backend.park_at(135.0, 45.0, timeout_s=0.05)
        assert result.startswith("ERROR")
        assert [f[4] for f in fake.written] == [_CMD_GOTO, _CMD_STOP]

    def test_park_home_ok_quand_position_stable(self) -> None:
        fake, backend = self._make_backend()

        class _Still(self._FakeSerial):
            def read(self, n: int) -> bytes:
                return _FRAME_HEADER + bytes([_CMD_POSITION_REPORT]) + struct.pack("<ff", 12.1, 41.09)

        still = _Still()
        backend._serial = still
        assert backend.park_home(timeout_s=2.0) == "OK"
        assert [f[4] for f in still.written] == [_CMD_PARK]

    def test_park_pole_goto_angle_horaire_nul_puis_stop(self) -> None:
        fake, backend = self._make_backend()

        class _Echo(self._FakeSerial):
            def read(self, n: int) -> bytes:
                goto = next(f for f in reversed(self.written) if f[4] == _CMD_GOTO)
                return _FRAME_HEADER + bytes([_CMD_POSITION_REPORT]) + goto[5:]

        echo = _Echo()
        backend._serial = echo
        assert backend.park_pole(timeout_s=2.0) == "OK"
        assert [f[4] for f in echo.written] == [_CMD_GOTO, _CMD_STOP]
        _, dec = struct.unpack_from("<ff", echo.written[0], offset=5)
        assert dec == pytest.approx(89.0)

    def test_echelle_axe_ar_amplifie_la_course_depuis_home(self) -> None:
        import datetime as _dt

        from satrx.antenna.exos2_backend import ExosIIBackend, _local_sidereal_time

        backend = ExosIIBackend("COM_TEST", 48.9, 2.5, ra_axis_scale=0.9)
        utc = _dt.datetime(2026, 10, 19, 15, 0, 0)
        lst = _local_sidereal_time(2.5, utc)
        # Cible vraie a 9 h de course depuis home (angle horaire -3 h) -> 10 h envoyees.
        ra_mount = backend.to_mount_ra((lst + 3.0) % 24.0, utc)
        assert ((lst - ra_mount + 12.0) % 24.0) == pytest.approx(10.0)
        assert backend.from_mount_ra(ra_mount, utc) == pytest.approx((lst + 3.0) % 24.0)
        # Home reste home, et une cible hors de portee est plafonnee avant la butee.
        assert backend.to_mount_ra((lst + 12.0) % 24.0, utc) == pytest.approx((lst + 12.0) % 24.0)
        ra_far = backend.to_mount_ra((lst - 11.5) % 24.0, utc)
        assert 23.9 < (lst - ra_far + 12.0) % 24.0 < 24.0

    def test_cible_crue_sous_l_horizon_est_rapprochee(self) -> None:
        import datetime as _dt

        from satrx.antenna.exos2_backend import MOUNT_MIN_EL_DEG, ExosIIBackend

        backend = ExosIIBackend("COM_TEST", 48.933333, 2.5, ra_axis_scale=0.94)
        utc = _dt.datetime(2026, 10, 19, 15, 0, 0)
        # Ouest a 10 deg : amplifiee de 6 %, la monture la croirait a -1 deg.
        ra, dec = azel_to_radec(270.0, 10.0, 48.933333, 2.5, utc)
        ra_mount = backend.to_mount_ra(ra, utc, dec)
        assert backend.last_goto_clamped
        travel, _ = backend._ra_travel(ra_mount, utc)
        assert backend._believed_el(travel, dec) == pytest.approx(MOUNT_MIN_EL_DEG, abs=0.01)
        # Une cible haute n'est pas touchee.
        ra, dec = azel_to_radec(90.0, 30.0, 48.933333, 2.5, utc)
        backend.to_mount_ra(ra, utc, dec)
        assert not backend.last_goto_clamped

    def test_park_at_goto_ignore_detecte_sans_attendre_le_timeout(self, monkeypatch) -> None:
        from satrx.antenna import exos2_backend as mod

        monkeypatch.setattr(mod, "GOTO_REFUSED_AFTER_S", 0.05)
        fake, backend = self._make_backend()

        class _Still(self._FakeSerial):
            def read(self, n: int) -> bytes:
                return _FRAME_HEADER + bytes([_CMD_POSITION_REPORT]) + struct.pack("<ff", 1.0, 41.0)

        still = _Still()
        backend._serial = still
        result = backend.park_at(135.0, 45.0, timeout_s=5.0)
        assert "ignore" in result
        assert [f[4] for f in still.written] == [_CMD_GOTO, _CMD_STOP]

    def test_echelle_unitaire_ne_change_rien(self) -> None:
        import datetime as _dt

        from satrx.antenna.exos2_backend import ExosIIBackend

        backend = ExosIIBackend("COM_TEST", 48.9, 2.5, ra_axis_scale=1.0)
        utc = _dt.datetime(2026, 10, 19, 15, 0, 0)
        assert backend.to_mount_ra(7.25, utc) == 7.25
        assert backend.from_mount_ra(7.25, utc) == 7.25

    def test_trames_espacees_d_un_intervalle_minimal(self) -> None:
        import time as _time

        fake, backend = self._make_backend()
        backend.min_frame_interval_s = 0.2
        t0 = _time.monotonic()
        backend.send_command("STOP")
        backend.send_command("STOP")
        backend.send_command("STOP")
        # marge pour la granularite de l'horloge Windows (~16 ms)
        assert _time.monotonic() - t0 >= 0.35
        assert len(fake.written) == 3

    def test_baud_rate_par_defaut(self) -> None:
        backend = ExosIIBackend("/dev/ttyUSB0", LAT, LON)
        assert backend._baud == BAUD_RATE

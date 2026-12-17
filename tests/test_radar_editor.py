"""Editorial behaviour at the bot and digest entry points, with offline data only."""

import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from radar_evidence_fixture import PAGE, model_review
from test_radar_delivery import load_script


def article(number):
    return dict(id=number, topic="automation", verdict="try", title=f"Материал №{number}.",
                url=f"https://example.org/post/{number}", change="Распознаёт строки накладных.",
                use="Сверить итог поставки до ввода в учёт.", limit="Рукопись не проверяли.",
                test="На тех же примерах сравнить число исправлений и время ввода.")


def feed(count):
    return {"generated_at": "2026-12-15T12:00:00+00:00",
            "items": [{"normalized_url": f"https://example.org/input/{i}", "title": f"Input {i}",
                       "published_at": "2026-12-15T07:00:00+00:00"}
                      for i in range(1, count + 1)], "errors": []}


class RadarEditor(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.auto = load_script("radar-auto")
        self.bot = load_script("tg-hype-bot")
        self.enterContext(patch("radar_evidence.ask_agent", side_effect=model_review))
        # Mock only the network boundary. Destination policy and response handling stay live.
        self.enterContext(patch("socket.getaddrinfo", return_value=[
            (2, 1, 6, "", ("93.184.216.34", 443))]))
        self.request = self.enterContext(patch("radar_links._request", return_value=(200, PAGE)))
        self.auto.STATE_DIR = self.root / "state"
        self.auto.STATE_FILE = self.auto.STATE_DIR / "last-runs.json"
        self.auto.LOCK_FILE = self.auto.STATE_DIR / "auto.lock"
        self.auto.DIGESTS_DIR = self.root / "digests"
        self.auto.ENV_FILE = self.root / "telegram.env"
        self.auto.ENV_FILE.write_text("TELEGRAM_BOT_TOKEN=fake\nTELEGRAM_ALLOWED_USER_ID=17\n")
        self.enterContext(patch("urllib.request.urlopen", side_effect=AssertionError("network")))
        self.enterContext(patch("subprocess.run", side_effect=AssertionError("external command")))
        self.enterContext(patch.object(self.auto, "find_agentapi", return_value="/test/agent"))
        self.enterContext(patch.object(self.bot, "find_bin", return_value="/test/agent"))
        self.enterContext(patch.object(sys, "argv", ["test", "--backoff-minutes", "0"]))
        self.enterContext(patch("sys.stderr", new_callable=io.StringIO))
        self.send = self.enterContext(patch.object(self.auto.TG_REPLY_MOD, "send_telegram_message"))

    def test_decision_first_numbered_references_and_no_invented_cutoff(self):
        source = "https://example.org/study"
        report = dict(claims=[
            dict(claim="Измерили ошибки", status="confirmed", evidence="У авторов 3% ошибок.", url=source),
            dict(claim="Проводит поставку", status="refuted", evidence="Записи нет.", url=source)],
            verdict="try", use="Попробовать сверку.", limit="Нет проверки на фото.",
            test="Откажись, если доля кликов ниже 1–2% за 2–4 недели.")
        with patch.object(self.bot, "ask_agent", return_value=json.dumps(report)):
            text = self.bot.analyze("fake", 17, "Проверь", None)
        self.assertTrue(text.startswith("🟢"))
        self.assertLess(text.index("Нет проверки"), text.index("Измерили"))
        self.assertEqual(text.count(source), 1)
        self.assertEqual(text.count("[1]"), 3)
        self.assertIn("3% ошибок", text)
        self.assertNotIn("1–2%", text)
        self.assertIn("тех же", text)
        self.assertIn("Опровергнуто", text)
        self.assertIn("Записи нет.", text)

    def test_digest_rejects_an_unsupported_cutoff_but_keeps_observations(self):
        story = dict(article(1), change="На тесте получили 1% ошибок.",
                     use="Сразу отключить, если ошибок больше 5%.",
                     test="Остановить пробу, если ошибок больше пяти процентов.")
        with patch.object(self.auto, "collect", return_value=feed(1)), \
                patch.object(self.auto, "ask_agent", return_value=json.dumps([story])):
            text, _ = self.auto.make_digest("daily", "fake", "2026-12-15")
        self.assertIn("1% ошибок", text)
        self.assertNotIn("5%", text)
        self.assertNotIn("пяти процентов", text)

    def test_repost_date_hidden_and_fresh_event_needs_its_own_date(self):
        data = feed(4)
        data.update(generated_at="2026-12-15T12:00:00+00:00", window_hours=168)
        via = [dict(date="2026-12-13T04:05:06+00:00", source="Обзор", url="https://example.org/list")]
        for item in data["items"]:
            item.update(source_type="social_reference", published_at=None, discovered_via=via)
        data["items"][3]["published_at"] = "2026-10-19T13:00:00+00:00"

        def editor(directory, *args):
            batch = (directory / "sources.json").read_text()
            self.assertNotIn("2026-12-13T04:05:06", batch)
            self.assertIn("2026-10-19", batch)
            return json.dumps([article(1), dict(article(2), event_date="2026-10-19"),
                               dict(article(3), event_date="2026-12-14"),
                               dict(article(4), event_date="2026-12-14", change="Опубликована новая версия.")])

        with patch.object(self.auto, "collect", return_value=data), \
                patch.object(self.auto, "ask_agent", side_effect=editor):
            text, urls = self.auto.make_digest("weekly", "fake", "2026-12-15")
        self.assertNotIn("Материал №1.", text)
        self.assertNotIn("Материал №2.", text)
        self.assertIn("Материал №3.", text)
        self.assertIn("Материал №4.", text)
        self.assertNotIn("2026-12-13", text)
        self.assertNotIn(data["items"][0]["normalized_url"], urls)

    def test_missing_page_does_not_confirm_or_disprove_a_claim(self):
        bad = "https://example.invalid/ad"
        for status in ("confirmed", "refuted", "partial"):
            report = dict(claims=[dict(claim="Поддерживает iiko", status=status,
                                       evidence="Опубликовано в блоге.", url=bad)],
                          verdict="try" if status != "refuted" else "skip",
                          use="Уверенный совет.", limit="Проверено.", test="Попробовать.")
            with patch.object(self.bot, "ask_agent", return_value=json.dumps(report)):
                text = self.bot.analyze("fake", 17, "Проверь", None)
            self.assertIn("Не подтверждено", text)
            self.assertNotIn("Уверенный совет", text)
            self.assertNotIn("Опровергнуто", text)
            self.assertNotIn(bad, text)

    def test_long_fields_are_shortened_without_dropping_negations_or_claims(self):
        source = "https://example.org/study"
        report = dict(claims=[
            dict(claim="Сверяет товары", status="partial",
                 evidence="Видит строки. " * 85 + "Но не сверяет цены.", url=source),
            dict(claim="Запись в iiko", status="unknown", evidence="Нет данных.")],
            verdict="watch", use="Изучить демонстрацию.", limit="Нет валидации.")
        short = "Видит строки, но не сверяет цены."
        with patch.object(self.bot, "ask_agent", side_effect=[json.dumps(report), json.dumps([short])]) as ask:
            text = self.bot.analyze("fake", 17, "Проверь", None)
        self.assertIn(short, text)
        self.assertIn("Запись в iiko", text)
        self.assertIn("Нет валидации.", text)
        self.assertIn("Частично подтверждено", text)
        self.assertLess(len(text), 480)
        self.assertEqual(ask.call_count, 2)
        self.assertNotEqual(ask.call_args_list[0].args[0], ask.call_args_list[1].args[0])

    def test_bad_revision_cannot_add_an_invented_target_or_erase_a_negative(self):
        long_text = "Сравни с текущим способом на тех же примерах. " * 5
        proof = "На образцах с печатями качество хуже. " * 6 + "Рукопись не проверяли."
        row = dict(article(1), limit=proof, test=long_text)
        changed = json.dumps(["Рукопись проверяли.", "Прекратить ниже пяти процентов."])
        with patch.object(self.auto, "collect", return_value=feed(1)), \
                patch.object(self.auto, "ask_agent", side_effect=[json.dumps([row]), changed]):
            text, _ = self.auto.make_digest("daily", "fake", "2026-12-15")
        self.assertIn("Рукопись не проверяли.", text)
        self.assertNotIn("пяти процентов", text)
        self.assertIn("тех же", text)

    def test_claim_with_a_blocked_link_does_not_hide_other_evidence(self):
        report = dict(claims=[
            dict(claim="Первая функция", status="confirmed", evidence="Есть в демо.", url="https://example.org/a"),
            dict(claim="Вторая функция", status="refuted", evidence="Не найдена.", url="https://example.org/b")],
            verdict="try", use="Попробуй обе", limit="Пока демо.", test="Сравнить время.")
        self.request.side_effect = [(200, PAGE), (404, None)]
        with patch.object(self.bot, "ask_agent", return_value=json.dumps(report)):
            text = self.bot.analyze("fake", 17, "Проверь", None)
        self.assertIn("Подтверждено · Первая функция", text)
        self.assertIn("Не подтверждено · Вторая функция", text)
        self.assertIn("https://example.org/a", text)
        self.assertNotIn("https://example.org/b", text)
        self.assertNotIn("Попробуй обе", text)

    def test_temporary_link_failure_in_a_previous_batch_keeps_its_duplicate_for_retry(self):
        data = feed(3)
        groups = [json.dumps([article(1), article(2)]), json.dumps([dict(id=3, duplicate_of=2)])]
        self.request.side_effect = [(200, PAGE), (503, None), (200, PAGE)]
        with patch.object(self.auto, "collect", return_value=data), \
                patch.object(self.auto, "BATCH_SIZE", 2), patch.object(self.auto, "ask_agent", side_effect=groups):
            self.assertEqual(self.auto.main(), 0)
            self.assertEqual(self.auto.main(), 0)
        self.assertEqual(self.send.call_count, 2)
        self.assertEqual(len(json.loads((self.auto.STATE_DIR / "seen.json").read_text())["weekly"]), 3)

    def test_supplement_never_moves_to_another_chat_and_survives_restart(self):
        data = feed(2)
        self.request.side_effect = [(200, PAGE), (503, None), (503, None), (200, PAGE)]
        with patch.object(self.auto, "collect", return_value=data) as fetch, \
                patch.object(self.auto, "ask_agent", return_value=json.dumps([article(1), article(2)])):
            self.assertEqual(self.auto.main(), 0)
            self.assertEqual(self.auto.main(), 0)
            self.assertEqual(self.send.call_count, 1)
            original = self.auto.ENV_FILE.read_text()
            self.auto.ENV_FILE.write_text(original.replace("=17", "=19"))
            self.assertEqual(self.auto.main(), 1)
            self.assertEqual(self.send.call_count, 1)
            self.auto.ENV_FILE.write_text(original)
            self.assertEqual(self.auto.main(), 0)
            self.assertEqual(self.send.call_count, 2)
            self.assertEqual(self.send.call_args.args[1], 17)
            fetch.assert_called_once()

    def test_old_mention_cannot_be_rebranded_as_new_at_the_same_url(self):
        data = feed(2)
        data["items"][0].update(published_at="2026-10-19T13:00:00+00:00", url=article(1)["url"])
        result = [dict(article(1), event_date="2026-12-15"), article(2)]
        with patch.object(self.auto, "collect", return_value=data), \
                patch.object(self.auto, "ask_agent", return_value=json.dumps(result)):
            text, _ = self.auto.make_digest("weekly", "fake", "2026-12-15")
        self.assertNotIn(article(1)["title"], text)
        self.assertIn(article(2)["title"], text)
        self.request.assert_called_once()

    def test_return_after_downtime_rechecks_an_outstanding_page_before_new_issue(self):
        data = feed(2)
        self.request.side_effect = [(200, PAGE), (503, None), (200, PAGE)]
        empty = dict(items=[], errors=[])
        with patch.object(self.auto, "collect", side_effect=[data, empty]), \
                patch.object(self.auto, "ask_agent", return_value=json.dumps([article(1), article(2)])):
            self.assertEqual(self.auto.main(), 0)
            state = self.auto.load_state()
            state["weekly"] = "2024-01-01T10:00:00+00:00"
            self.auto.save_state(state)
            self.assertEqual(self.auto.main(), 0)
        self.assertEqual(self.send.call_count, 2)
        self.assertIn("Материал №2.", self.send.call_args.args[2])
        self.assertNotIn("page_retries", self.auto.load_state())

    def test_outage_outlives_the_next_empty_issue(self):
        data = feed(2)
        self.request.side_effect = [(200, PAGE), (503, None), (503, None), (200, PAGE)]
        with patch.object(self.auto, "collect", side_effect=[data, dict(items=[], errors=[])]), \
                patch.object(self.auto, "ask_agent", return_value=json.dumps([article(1), article(2)])):
            self.assertEqual(self.auto.main(), 0)
            state = self.auto.load_state()
            state["weekly"] = "2024-01-01T10:00:00+00:00"
            self.auto.save_state(state)
            self.assertEqual(self.auto.main(), 0)
            self.assertEqual(self.send.call_count, 1)
            self.assertEqual(self.auto.main(), 0)
        self.assertEqual(self.send.call_count, 2)
        self.assertIn("Материал №2.", self.send.call_args.args[2])
        self.assertNotIn("page_retries", self.auto.load_state())
        archive = next(self.auto.DIGESTS_DIR.glob("weekly-*.md")).read_text()
        self.assertEqual(archive.count("Материал №1."), 1)
        self.assertEqual(archive.count("Материал №2."), 1)

    def test_unavailable_during_analysis_is_retried_unlike_final_rejection(self):
        data = feed(4)
        rows = [article(1), dict(id=2, skip="unavailable", reason="Тайм-аут"),
                dict(id=3, skip="unverified", reason="Источник временно вернул 503"),
                dict(id=4, skip="unverified", reason="Нет подтверждений у автора.")]
        with patch.object(self.auto, "collect", return_value=data) as fetch, \
                patch.object(self.auto, "ask_agent", side_effect=[
                    json.dumps(rows), json.dumps([article(2)]), json.dumps([article(3)])]) as agent:
            self.assertEqual(self.auto.main(), 0)
            seen = self.auto.STATE_DIR / "seen.json"
            self.assertEqual(set(json.loads(seen.read_text())["weekly"]),
                             {data["items"][i]["normalized_url"] for i in [0, 3]})
            self.assertEqual(self.auto.main(), 0)
            fetch.assert_called_once()
            self.assertEqual(agent.call_count, 3)
            self.assertEqual(self.send.call_count, 2)
            self.assertNotIn("Материал №1.", self.send.call_args.args[2])
            self.assertEqual(len(json.loads(seen.read_text())["weekly"]), 4)

    def test_roundup_timestamp_and_fragment_cannot_resurrect_stale_material(self):
        data = feed(4)
        data["items"][0].update(source_type="newsletter", url="https://example.org/roundup")
        for i in [1, 2]:
            data["items"][i].update(published_at="2026-10-19T13:00:00Z", url="https://example.org/old")
        rows = [article(1), dict(article(2), url="https://example.org/old#today", event_date="2026-12-15"),
                dict(article(3), url="https://example.org/new", event_date="2026-12-15"), article(4)]
        with patch.object(self.auto, "collect", return_value=data), \
                patch.object(self.auto, "ask_agent", return_value=json.dumps(rows)):
            text, urls = self.auto.make_digest("daily", "fake", "2026-12-15")
        self.assertEqual(set(urls), {i["normalized_url"] for i in data["items"][2:]})
        self.assertNotIn("Материал №1.", text)
        self.assertNotIn("Материал №2.", text)
        self.assertIn("Материал №3.", text)

    def test_revision_cannot_flip_a_negative_or_erase_measurements(self):
        original = "На 120 образцах 3% ошибок. Цены не сверяет. " + "Пояснение. " * 18
        report = dict(claims=[dict(claim="Сверка", status="partial", evidence=original,
                                   url=article(1)["url"])], verdict="watch", use="Учёт.", limit="Нет данных.")
        for shorter in ["Цены сверяет без проблем.", "Цены не сверяет.", "На 120 образцах 3% ошибок. Цены сверяет без проблем."]:
            with patch.object(self.bot, "ask_agent", side_effect=[json.dumps(report), json.dumps([shorter])]):
                answer = self.bot.analyze("fake", 17, "Проверь", None)
            with patch.object(self.auto, "collect", return_value=feed(1)), \
                    patch.object(self.auto, "ask_agent", side_effect=[
                        json.dumps([dict(article(1), change=original)]), json.dumps([shorter])]):
                text, _ = self.auto.make_digest("daily", "fake", "2026-12-15")
            for value in (answer, text):
                self.assertIn("На 120 образцах 3% ошибок. Цены не сверяет.", value)

    def test_advice_is_not_a_quota_or_a_fake_norm(self):
        story = dict(article(1), limit="Допустимо до 5% ошибок.", use="Запускай после 20 заявок.",
                     test="Сравнить время и ошибки на десяти файлах.")
        observation = dict(article(2), use="С 9 декабря доступна выгрузка. Её нужно сравнить с ручной.",
                           limit="Требуется сервер. На 120 образцах получили 3% ошибок.")
        with patch.object(self.auto, "collect", return_value=feed(2)), \
                patch.object(self.auto, "ask_agent", return_value=json.dumps([story, observation])):
            text, _ = self.auto.make_digest("daily", "fake", "2026-12-15")
        for phrase in ("до 5%", "20 заявок", "десяти файлах"):
            self.assertNotIn(phrase, text)
        for phrase in ("тех же", observation["use"], observation["limit"]):
            self.assertIn(phrase, text)

    def test_page_status_is_shared_across_the_whole_issue(self):
        self.request.side_effect = [(200, PAGE), (503, None), (200, PAGE)]
        groups = [json.dumps([article(1)]), json.dumps([dict(article(1), id=2)])]
        with patch.object(self.auto, "collect", return_value=feed(2)), patch.object(self.auto, "BATCH_SIZE", 1), \
                patch.object(self.auto, "ask_agent", side_effect=groups):
            self.assertEqual(self.auto.main(), 0)
            self.assertEqual(self.auto.main(), 0)
        self.request.assert_called_once()
        self.send.assert_called_once()
        self.assertEqual(len(json.loads((self.auto.STATE_DIR / "seen.json").read_text())["weekly"]), 2)

    def test_partial_feed_with_only_temporary_failure_keeps_candidate(self):
        data = dict(feed(1), errors=[{"error": "different feed failed"}])
        unavailable = [dict(id=1, skip="unavailable", reason="Автор не ответил")]
        with patch.object(self.auto, "collect", side_effect=[data, dict(items=[], errors=[])]), \
                patch.object(self.auto, "ask_agent", side_effect=[json.dumps(unavailable), json.dumps([article(1)])]):
            self.assertEqual(self.auto.main(), 1)
            self.send.assert_not_called()
            state = self.auto.load_state()
            self.assertNotIn("weekly", state)
            self.assertNotIn("daily", state)
            self.assertIn("page_retries", state)
            self.assertFalse((self.auto.STATE_DIR / "seen.json").exists())
            self.assertEqual(self.auto.main(), 0)
        self.send.assert_called_once()
        self.assertIn("Материал №1.", self.send.call_args.args[2])
        self.assertNotIn("page_retries", self.auto.load_state())
        self.assertIn(data["items"][0]["normalized_url"],
                      json.loads((self.auto.STATE_DIR / "seen.json").read_text())["weekly"])

    def test_all_collection_tracking_aliases_stay_stale(self):
        data = feed(2)
        original = "https://example.org/old?article=2"
        data["items"][0].update(published_at="2026-10-19T13:00:00Z", url=original)
        for key in ["mc_cid", "mc_eid", "source", "ref", "utm_campaign", "gclid", "fbclid"]:
            alias = original + "&" + key + "=new#today"
            rows = [dict(article(1), url=alias, event_date="2026-12-15"), article(2)]
            with patch.object(self.auto, "collect", return_value=data), \
                    patch.object(self.auto, "ask_agent", return_value=json.dumps(rows)):
                text, _ = self.auto.make_digest("daily", "fake", "2026-12-15")
            self.assertNotIn("Материал №1.", text)
            self.assertIn("Материал №2.", text)

    def test_standalone_negative_is_protected_in_both_channels(self):
        phrase = "На 120 образцах 3% ошибок. Сверки цен нет."
        original = phrase + " Подробности." * 20
        edited = json.dumps(["На 120 образцах 3% ошибок. Сверка цен есть."])
        report = dict(claims=[dict(claim="Сверка", status="partial", evidence=original,
                                   url=article(1)["url"])], verdict="watch", use="Учёт.", limit="Риск.")
        with patch.object(self.bot, "ask_agent", side_effect=[json.dumps(report), edited]):
            answer = self.bot.analyze("fake", 17, "Проверь", None)
        with patch.object(self.auto, "collect", return_value=feed(1)), \
                patch.object(self.auto, "ask_agent", side_effect=[
                    json.dumps([dict(article(1), change=original)]), edited]):
            text, _ = self.auto.make_digest("daily", "fake", "2026-12-15")
        for result in (answer, text):
            self.assertIn(phrase, result)

    def test_unattributed_percent_is_not_an_operating_rule(self):
        rows = [dict(article(1), limit="При 5% ошибок сверни пилот."),
                dict(article(2), limit="На 120 образцах измерили 5% ошибок.",
                     use="Схема возвращает 5 полей, но не список товаров.")]
        with patch.object(self.auto, "collect", return_value=feed(2)), \
                patch.object(self.auto, "ask_agent", return_value=json.dumps(rows)):
            text, _ = self.auto.make_digest("daily", "fake", "2026-12-15")
        self.assertNotIn("сверни пилот", text)
        self.assertIn(rows[1]["limit"], text)
        self.assertIn(rows[1]["use"], text)

    def test_same_day_recovery_and_fresh_collection_both_remain_archived(self):
        broken = dict(feed(1), errors=[{"error": "separate feed"}])
        fresh = feed(1)
        fresh["items"][0]["normalized_url"] = "https://example.org/new"
        unavailable = dict(id=1, skip="unavailable", reason="Тайм-аут")
        responses = [json.dumps([r]) for r in [unavailable, article(1), dict(article(2), id=1)]]
        with patch.object(self.auto, "collect", side_effect=[broken, fresh]), \
                patch.object(self.auto, "ask_agent", side_effect=responses):
            self.assertEqual(self.auto.main(), 1)
            self.assertEqual(self.auto.main(), 0)
            self.assertEqual(self.auto.main(), 0)
        self.assertEqual(self.send.call_count, 2)
        sent = "\n".join(call.args[2] for call in self.send.call_args_list)
        archive, = self.auto.DIGESTS_DIR.glob("weekly-*.md")
        for i in [1, 2]:
            self.assertEqual(sent.count(article(i)["title"]), 1)
            self.assertEqual(archive.read_text().count(article(i)["title"]), 1)
        self.assertEqual(len(json.loads((self.auto.STATE_DIR / "seen.json").read_text())["weekly"]), 2)

    def test_numeric_version_does_not_remove_warnings_or_allow_thresholds(self):
        for prefix in ("В версии 2.0", "В v2.0.1", "В редакции 3", "В API 3.1"):
            note = f"Работает с PDF. {prefix} не читает таблицы."
            limit = note + " При 5% ошибок сверни пилот."
            report = dict(claims=[dict(claim="Разбор PDF", status="partial", evidence="Есть пример.",
                                       url=article(1)["url"])], verdict="watch", use="Учёт.", limit=limit)
            with patch.object(self.bot, "ask_agent", return_value=json.dumps(report)):
                answer = self.bot.analyze("fake", 17, "Проверь", None)
            with patch.object(self.auto, "collect", return_value=feed(1)), \
                    patch.object(self.auto, "ask_agent", return_value=json.dumps([dict(article(1), limit=limit)])):
                text, _ = self.auto.make_digest("daily", "fake", "2026-12-15")
            for result in (answer, text):
                self.assertIn(note, result)
                self.assertNotIn("5%", result)

    def test_transient_page_does_not_block_or_repeat_a_delivered_story(self):
        self.request.side_effect = [(200, PAGE), (503, None), (200, PAGE)]
        data = feed(3)
        response = json.dumps([article(1), article(2), dict(id=3, duplicate_of=2)])
        with patch.object(self.auto, "collect", return_value=data) as fetch, \
                patch.object(self.auto, "ask_agent", return_value=response) as agent:
            self.assertEqual(self.auto.main(), 0)
            self.assertIn("Материал №1.", self.send.call_args.args[2])
            self.assertNotIn("Материал №2.", self.send.call_args.args[2])
            history = self.auto.STATE_DIR / "seen.json"
            self.assertEqual(set(json.loads(history.read_text())["weekly"]),
                             {data["items"][0]["normalized_url"]})
            self.assertEqual(self.auto.main(), 0)
            self.assertEqual(self.auto.main(), 0)
            fetch.assert_called_once()
            agent.assert_called_once()
        self.assertEqual(self.send.call_count, 2)
        self.assertNotIn("Материал №1.", self.send.call_args.args[2])
        self.assertIn("Материал №2.", self.send.call_args.args[2])
        self.assertEqual(set(json.loads(history.read_text())["weekly"]),
                         {item["normalized_url"] for item in data["items"]})
        archive = "\n".join(f.read_text() for f in self.auto.DIGESTS_DIR.glob("weekly-*.md"))
        for i in [1, 2]:
            self.assertEqual(archive.count(f"Материал №{i}."), 1)

    def test_collection_keeps_all_candidates_unless_manually_limited(self):
        cfg = self.root / "sources.json"
        cfg.write_text(json.dumps({"rss_feeds": [{"id": "test"}]}))
        items = [dict(source_id="test", source_type="official_feed", title=str(i), snippet="",
                      url=f"https://example.org/input/{i}") for i in range(81)]
        items.append(dict(items[0], url=items[0]["url"] + "?utm_source=repeat"))
        for mode, flags, expected in (("daily", [], 81), ("weekly", [], 81), ("daily", ["--max-items", "3"], 3)):
            args = ["fetch", "--mode", mode, "--sources", str(cfg), "--state-dir", str(self.root),
                    "--dry-run", *flags]
            with self.subTest(mode=mode, flags=flags), patch.object(sys, "argv", args), \
                    patch.object(self.auto.FETCH, "parse_feed", return_value=items), \
                    patch("sys.stdout", new_callable=io.StringIO) as stdout:
                stdout.reconfigure = lambda **kwargs: None
                self.assertEqual(self.auto.FETCH.main(), 0)
                result = json.loads(stdout.getvalue())
                self.assertEqual(result["new_count"], expected)
                self.assertEqual(len({x["normalized_url"] for x in result["items"]}), expected)
                self.assertFalse((self.root / "seen.json").exists())

    def test_all_useful_news_survives_batch_and_telegram_boundaries(self):
        data = feed(73)
        reviewed = []

        def editor(directory, agent, model, title, prompt):
            batch = json.loads((directory / "sources.json").read_text())
            self.assertIn("SEO", prompt)
            self.assertIn("интерфейс", prompt.lower())
            ids = [row["id"] for row in batch["items"]]
            reviewed.extend(ids)
            return json.dumps([article(i) for i in reversed(ids)])

        with patch.object(self.auto, "collect", return_value=data), \
                patch.object(self.auto, "ask_agent", side_effect=editor) as analyze:
            self.assertEqual(self.auto.main(), 0)
            self.assertGreater(analyze.call_count, 1)
            self.assertEqual(reviewed, list(range(1, 74)))
            self.assertGreater(self.send.call_count, 1)
            sent = "\n".join(c.args[2] for c in self.send.call_args_list)
            archive = next(self.auto.DIGESTS_DIR.glob("weekly-*.md")).read_text()
            for i in reviewed:
                self.assertEqual(sent.count(f"Материал №{i}."), 1)
                self.assertEqual(archive.count(f"Материал №{i}."), 1)
            seen = self.auto.FETCH.load_seen(self.auto.STATE_DIR / "seen.json")
            self.assertEqual(set(seen["weekly"]), {item["normalized_url"] for item in data["items"]})

    def test_incomplete_or_circular_decisions_cannot_mark_issue_done(self):
        skipped = dict(id=2, skip="ad", reason="Только рекламное предложение.")
        ref = dict(id=1, duplicate_of=2)
        bad = [[article(1)], [article(1), article(1)], [article(2), article(3)],
               [ref, dict(id=2, duplicate_of=1)], [ref, skipped], [dict(id=1, duplicate_of=3), article(2)],
               [dict(article(1), url=""), skipped], [dict(article(1), url="https://"), skipped],
               [dict(article(1), test=""), skipped], [dict(article(1), id=True), skipped],
               [dict(article(1), skip="ad"), skipped], [article(1), dict(id=2, skip="too_many")]]
        for result in ["NO_NEWS", "https://example.org/incomplete", *map(json.dumps, bad)]:
            with self.subTest(result=result), patch.object(self.auto, "collect", return_value=feed(2)), \
                    patch.object(self.auto, "ask_agent", return_value=result):
                self.assertEqual(self.auto.main(), 1)
                self.send.assert_not_called()
                self.assertEqual(set(self.auto.load_state()), {"last_error"})
                self.assertFalse((self.auto.STATE_DIR / "seen.json").exists())
                self.assertFalse(self.auto.DIGESTS_DIR.exists())

    def test_failure_after_a_complete_batch_keeps_everything_retryable(self):
        def editor(directory, *args):
            items = json.loads((directory / "sources.json").read_text())["items"]
            return json.dumps([article(row["id"]) for row in items] if items[0]["id"] == 1 else [])

        with patch.object(self.auto, "collect", return_value=feed(73)), \
                patch.object(self.auto, "ask_agent", side_effect=editor) as analyze:
            self.assertEqual(self.auto.main(), 1)
            self.assertEqual(analyze.call_count, 2)
            self.send.assert_not_called()
            self.assertFalse((self.auto.STATE_DIR / "seen.json").exists())
            self.assertEqual(set(self.auto.load_state()), {"last_error"})

    def test_daily_merges_duplicates_and_reports_partial_sources(self):
        data = feed(3)
        data["errors"] = [{"source": "broken", "error": "private error detail"}]
        decisions = [dict(id=1, duplicate_of=2), article(2), dict(id=3, skip="ad", reason="Реклама")]
        with patch.object(self.auto, "collect", return_value=data), \
                patch.object(self.auto, "ask_agent", return_value=json.dumps(decisions)):
            text, urls = self.auto.make_digest("daily", "fake", "2026-12-15")
        self.assertIn("часть источников", text.lower())
        self.assertNotIn("private error detail", text)
        self.assertEqual(text.count("Материал №"), 1)
        self.assertNotIn("Реклама", text)
        for key in ("url", "change", "use", "limit", "test"):
            self.assertIn(article(2)[key], text)
        self.assertEqual(len(urls), 3)

    def test_merge_across_batches_only_targets_a_published_story(self):
        data = feed(4)

        def editor(directory, *args):
            batch = json.loads((directory / "sources.json").read_text())
            if batch["items"][0]["id"] == 1:
                self.assertEqual(batch["previous"], [])
                return json.dumps([article(1), dict(id=2, skip="no_change", reason="Старый анонс")])
            self.assertEqual([x["id"] for x in batch["previous"]], [1])
            return json.dumps([dict(id=3, duplicate_of=target), dict(article(4), topic="search")])

        with patch.object(self.auto, "collect", return_value=data), patch.object(self.auto, "BATCH_SIZE", 2), \
                patch.object(self.auto, "ask_agent", side_effect=editor):
            target = 2
            with self.assertRaises(ValueError):
                self.auto.make_digest("daily", "fake", "2026-12-15")
            target = 1
            text, urls = self.auto.make_digest("daily", "fake", "2026-12-15")
        self.assertIn("Материал №1.", text)
        self.assertIn("Материал №4.", text)
        self.assertIn("SEO", text)
        self.assertEqual(len(urls), 4)

    def test_exact_repeats_merge_but_different_changes_at_one_url_survive(self):
        first = article(1)
        decisions = [first, dict(first, id=2), dict(first, id=3), dict(first, id=4, change="Сверяет НДС.")]
        with patch.object(self.auto, "collect", return_value=feed(4)), patch.object(self.auto, "BATCH_SIZE", 2), \
                patch.object(self.auto, "ask_agent", side_effect=[json.dumps(decisions[:2]), json.dumps(decisions[2:])]):
            text, urls = self.auto.make_digest("daily", "fake", "2026-12-15")
        self.assertEqual(len(urls), 4)
        self.assertEqual(text.count(first["change"]), 1)
        self.assertEqual(text.count("Сверяет НДС."), 1)
        self.assertTrue(text.splitlines()[0].endswith("· 2"))

    def test_ambiguous_last_batch_does_not_send_or_advance_history(self):
        repeated = json.dumps([article(2)]).replace('"id": 2', '"id": 1, "id": 2')
        conflict = json.dumps([dict(article(2), status="unknown", evidence="Нет источника.")])
        for last in (repeated, conflict):
            with self.subTest(last=last), patch.object(self.auto, "collect", return_value=feed(2)), \
                    patch.object(self.auto, "BATCH_SIZE", 1), \
                    patch.object(self.auto, "ask_agent", side_effect=[json.dumps([article(1)]), last]):
                self.assertEqual(self.auto.main(), 1)
                self.send.assert_not_called()
                self.assertEqual(set(self.auto.load_state()), {"last_error"})
                self.assertFalse((self.auto.STATE_DIR / "seen.json").exists())
                self.assertFalse(self.auto.DIGESTS_DIR.exists())

    def test_only_supported_try_can_show_a_trial(self):
        for status in ("unknown", "refuted", "confirmed", "partial"):
            for verdict in ("watch", "know", "skip", "try"):
                response = dict(claims=[dict(claim="Сверяет таблицы", status=status, evidence="Разбор.",
                                             url="https://example.org/docs")],
                                verdict=verdict, use="Учёт", limit="Условия", test="ПРОБА-123")
                with self.subTest(status=status, verdict=verdict), \
                        patch.object(self.bot, "ask_agent", return_value=json.dumps(response)):
                    if verdict == "try" and status in ("unknown", "refuted"):
                        with self.assertRaises(ValueError):
                            self.bot.analyze("fake", 17, "Проверь", None)
                    else:
                        text = self.bot.analyze("fake", 17, "Проверь", None)
                        self.assertEqual("ПРОБА-123" in text, verdict == "try")

    def test_invalid_source_ports_are_rejected(self):
        for port in ("abc", "65536", "0", ""):
            response = json.dumps([dict(article(1), url=f"https://example.org:{port}/news")])
            with self.subTest(port=port), patch.object(self.auto, "collect", return_value=feed(1)), \
                    patch.object(self.auto, "ask_agent", return_value=response), self.assertRaises(ValueError):
                self.auto.make_digest("daily", "fake", "2026-12-15")

    def test_quiet_week_records_reviewed_urls_without_archive_or_send(self):
        data = feed(2)
        answers = [dict(id=i, skip="unverified", reason="Нет источника") for i in [1, 2]]
        with patch.object(self.auto, "collect", return_value=data), \
                patch.object(self.auto, "ask_agent", return_value=json.dumps(answers)):
            self.assertEqual(self.auto.main(), 0)
        self.assertIn("weekly", self.auto.load_state())
        seen = self.auto.FETCH.load_seen(self.auto.STATE_DIR / "seen.json")
        self.assertEqual(set(seen["weekly"]), {item["normalized_url"] for item in data["items"]})
        self.assertEqual(seen["daily"], {})
        self.send.assert_not_called()
        self.assertFalse(self.auto.DIGESTS_DIR.exists())

    def test_source_configuration_still_valid_for_radar(self):
        reader = load_script("radar-ui")
        config = reader.load_sources_normalized()
        self.assertEqual(reader.validate_sources_payload(config), (True, ""))
        live = {feed["id"] for feed in config["rss_feeds"] if feed["enabled"]}
        self.assertTrue({"codex_releases", "t3_code_releases", "search_central", "n8n_releases"} <= live)

    def test_fact_check_separates_evidence_from_practical_decision(self):
        response = dict(claims=[dict(claim="Читает накладные", status="confirmed", evidence="Есть пример.",
                                     url="https://example.org/docs"),
                                dict(claim="Экономия 90%", status="unknown", evidence="Нет замеров.")],
                        verdict="try", use="Сверить закупку.", limit="Ошибки в ценах.",
                        test="Сравнить время и ошибки на тех же файлах.")
        with patch.object(self.bot, "ask_agent", return_value=json.dumps(response)) as ask:
            answer = self.bot.analyze("fake", 17, "Проверь этот сервис", None)
            prompt = ask.call_args.args[-1]
        self.assertIn("SEO", prompt)
        self.assertIn("накладн", prompt.lower())
        self.assertIn("https://example.org/docs", answer)
        self.assertIn("не подтверждено", answer.lower())
        self.assertIn(response["test"], answer)
        self.assertNotIn("unknown", answer)
        with patch.object(self.bot, "ask_agent", return_value="MEDIA_UNAVAILABLE"):
            self.assertIn("скриншот", self.bot.analyze("fake", 17, "Видно?", None))
        response["claims"][0].pop("url")
        with patch.object(self.bot, "ask_agent", return_value=json.dumps(response)), self.assertRaises(ValueError):
            self.bot.analyze("fake", 17, "Проверь", None)
        response["claims"].pop(0)
        with patch.object(self.bot, "ask_agent", return_value=json.dumps(response)), self.assertRaises(ValueError):
            self.bot.analyze("fake", 17, "Проверь", None)

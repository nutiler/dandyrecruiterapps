"""Offline bot-level tests. All member data is invented."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import bot
from test_discord_reader import NOW, MEMBER, CHANNEL_ID, SERVER_ID, TEXT, msg


class Bot(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.path = self.root / "config.json"
        self.member = dict(discord_id=MEMBER, character="Example Player", opt_in=True)
        self.cfg = dict(guild_id=SERVER_ID, channel_id=CHANNEL_ID, members=[self.member], poll_seconds=600)
        self.save()
        mock = patch("discord_reader.http.client.HTTPSConnection", side_effect=AssertionError("Live call"))
        mock.start()
        self.addCleanup(mock.stop)

    def save(self):
        self.path.write_text(json.dumps(self.cfg),encoding="utf-8")

    def test_reconcile_report_and_revoke(self):
        pages = [{"flags":1<<18},{"guild_id":SERVER_ID,"id":CHANNEL_ID,"type":0},
                 [msg(1),msg(187,text="Different example here"),msg(500,webhook_id="123"),msg(31*86400)]]
        with patch("time.time",return_value=NOW), patch("discord_reader._get",side_effect=pages):
            bot.cycle(self.root,self.path,"sync","test-only")
            bot.cycle(self.root,self.path,"offline")
        result=json.loads((self.root/"standings.json").read_text())
        self.assertEqual(result["rows"],[dict(character="Example Player",level=0,xp=20,days=1)])
        self.assertNotIn(MEMBER,(self.root/"standings.html").read_text(encoding="utf-8"))
        self.assertNotIn(TEXT.encode(),(self.root/"activity.sqlite3").read_bytes())
        self.member["opt_in"]=False
        self.save()
        with patch("time.time",return_value=NOW), patch("discord_reader.read_token",side_effect=AssertionError):
            bot.cycle(self.root,self.path,"sync")
        self.assertEqual(json.loads((self.root/"standings.json").read_text())["rows"],[])

    def test_revoke_during_token_prompt(self):
        def revoke():
            self.member["opt_in"]=False
            self.save()
            bot.cycle(self.root,self.path,"offline")
            return "test-only"
        with patch("discord_reader.read_token",side_effect=revoke), patch("discord_reader.sync") as sync:
            bot.cycle(self.root,self.path,"sync")
        sync.assert_not_called()
        self.assertEqual(json.loads((self.root/"standings.json").read_text())["rows"],[])

    def test_revoke_while_fetching_page(self):
        def respond(token,path):
            if "applications/" in path:
                return {"flags":1<<18}
            if "messages?" not in path:
                return {"guild_id":SERVER_ID,"id":CHANNEL_ID,"type":0}
            self.member["opt_in"]=False
            self.save()
            return [msg(1),msg(31*86400)]
        with patch("time.time",return_value=NOW), patch("discord_reader._get",side_effect=respond):
            bot.cycle(self.root,self.path,"sync","test-only")
            self.assertFalse(self.member["opt_in"])
            with bot.closing(bot.sqlite3.connect(self.root/"activity.sqlite3")) as db:
                self.assertEqual(bot.reader.stats(db)["messages"],0)
        self.assertEqual(json.loads((self.root/"standings.json").read_text())["rows"],[])

    def test_bad_config(self):
        for extra in ({"token":"placeholder"},{"poll_seconds":1},{"guild_id":"a"},
                      {"members":[self.member,self.member]},
                      {"members":[{**self.member,"character":"<test>"}]}):
            with self.subTest(case=list(extra)):
                self.path.write_text(json.dumps({**self.cfg,**extra}))
                with self.assertRaises(ValueError):
                    bot.configuration(self.path)

    def test_day_limits(self):
        midnight = NOW//86400*86400-86400
        messages = [dict(at=midnight+i*91,id=str(i),source="discord",author=MEMBER,
                         fingerprint=str(i),quality=True) for i in range(30)]
        messages += [messages[0],{**messages[0],"at":midnight+5000,"id":"repeat"},
                     {**messages[1],"id":"fast","at":midnight+10},
                     {**messages[0],"id":"mirror","source":"wow"}]
        rows=bot.standings(messages,{MEMBER:"Example Player"},NOW)
        self.assertEqual((rows[0]["xp"],rows[0]["level"],rows[0]["days"]),(200,1,1))

    def test_html_escaping(self):
        bot.publish(self.root,[dict(character="<test>",level=3,xp=400,days=6)],NOW)
        self.assertIn("&lt;test&gt;",(self.root/"standings.html").read_text(encoding="utf-8"))


if __name__=="__main__":
    unittest.main()

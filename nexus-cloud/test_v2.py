"""Offline integration checks. Git is real. Docker calls are simulated."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import deploy
import github_auth
from types import SimpleNamespace


class DeploymentTests(unittest.TestCase):
    def test_account(self):
        with patch("github_auth.subprocess.run", side_effect=[
                SimpleNamespace(stdout=""), SimpleNamespace(stdout="test-user\n")]) as run:
            github_auth._run(True)
            self.assertIn("--browser",run.call_args_list[0].args[0])
            self.assertEqual(github_auth.snapshot()["accounts"],["test-user"])
        with patch("deploy.command",side_effect=ValueError("mock clone")) as run:
            with self.assertRaises(ValueError):
                deploy.checkout("https://github.com/example/private",Path("unused"),"test-user")
            self.assertIn("credential.helper=manager",run.call_args.args)
            self.assertIn("credential.username=test-user",run.call_args.args)

    def test_source(self):
        for bad in ["http://github.com/a/b","https://evil.org/a/b","https://github.com/org/..",
                    "https://github.com/a/b?token=x","https://user@github.com/a/b"]:
            with self.assertRaises(ValueError):
                deploy.source(bad,8080)
        self.assertEqual(deploy.source("https://github.com/test/project.git",80)["repo"],
                         "https://github.com/test/project")

    def test_lifecycle(self):
        calls = []
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            origin = Path(tmp)/"origin"
            origin.mkdir()
            (origin/"Dockerfile").write_text("FROM scratch")
            deploy.command("git","init",cwd=origin)
            deploy.command("git","add","Dockerfile",cwd=origin)
            deploy.command("git","-c","user.name=Test","-c","user.email=test@example.org",
                           "commit","-m","Sample",cwd=origin)
            expected = deploy.command("git","rev-parse","HEAD",cwd=origin)
            bundle=Path(tmp)/"project.bundle"
            deploy.command("git","bundle","create",str(bundle),"--all",cwd=origin)
            real = deploy.command
            def fake(*args,**kw):
                if args[0]=="git":
                    if args[1]=="clone":
                        args=("git","clone","--",str(bundle),args[-1])
                    return real(*args,**kw)
                calls.append(args)
                if args[1]=="build":
                    self.assertTrue((Path(args[-1])/"Dockerfile").is_file())
                    self.assertFalse((Path(args[-1])/".git").exists())
                    Path(args[3]).write_text("sha256:"+"a"*64)
                if args[1]=="ps":
                    if "status=created" in args:
                        return ""
                    return "b"*64+" "+("exited" if calls[-2][1]=="stop" else "running")
                if args[1]=="create":
                    self.assertRegex(args[args.index("--publish")+1],r"^127\.0\.0\.1:[1-9][0-9]{0,4}:8080$")
                    return "b"*64
                if args[1]=="port":
                    return "127.0.0.1:50001"
                return ""
            with patch.object(deploy,"STORE",Path(tmp)/"config"), patch.object(deploy,"command",fake), patch.object(deploy,"engine",return_value="Ready"), patch.object(deploy.Container,"follow"):
                app=deploy.Container("demo",deploy.source("https://github.com/test/project",8080),print)
                app.submit("build")
                app.thread.join()
                self.assertEqual(app.state,"Running")
                self.assertEqual(app.config["revision"],expected)
                self.assertEqual(app.port,50001)
                with patch.object(app,"build",side_effect=ValueError("Test failure")):
                    app.execute("build")
                self.assertEqual(app.state,"Running")
                app.execute("restart")
                app.execute("stop")
                self.assertIsNone(app.port)
                self.assertEqual(app.config["cid"],"b"*64)
                self.assertEqual([a[1] for a in calls],["build","create","start","port","ps","ps","stop","start","port","ps","stop"])

    def test_recover_timeout(self):
        image = "sha256:"+"a"*64
        cid = "d"*64
        with tempfile.TemporaryDirectory() as temp, patch.object(deploy,"STORE",Path(temp)), patch.object(deploy,"engine",return_value="Ready"), patch.object(deploy.Container,"follow"):
            app = deploy.Container("demo",dict(repo="example",internal=521,host_port=49521,image=image),print)
            mapping = '{"521/tcp":[{"HostIp":"127.0.0.1","HostPort":"49521"}]}'
            with patch.object(deploy,"command",side_effect=[cid,image+" "+mapping,ValueError("timeout")]) as call:
                app.execute("start")
                self.assertEqual([c.args[1] for c in call.call_args_list],["ps","inspect","start"])
                self.assertEqual(app.state,"Failed")
            saved = deploy.json.loads(app.path.read_text())
            self.assertEqual(saved["cid"],cid)
            restored = deploy.Container("demo",saved,print)
            with patch.object(deploy,"command",side_effect=[cid+" created",cid,"127.0.0.1:49521"]) as call:
                restored.execute("start")
                self.assertEqual([c.args[1] for c in call.call_args_list],["ps","start","port"])
                self.assertEqual(restored.port,49521)


    def test_late_start(self):
        cid = "e"*64
        app = deploy.Container("demo",dict(repo="example",internal=521,cid=cid,image="sha256:"+"a"*64,host_port=51000),print)
        with patch.object(deploy,"engine",return_value="Ready"), patch.object(app,"follow"), patch("deploy.time.sleep"), patch.object(deploy,"command",side_effect=[
                cid+" created",deploy.CommandTimeout("timeout"),cid+" created",cid+" running","127.0.0.1:51000"]) as calls:
            app.execute("start")
            self.assertEqual(app.state,"Running")
            self.assertEqual(app.problem,"")
            self.assertEqual([c.args[1] for c in calls.call_args_list],["ps","start","ps","ps","port"])

    def test_migrate_created(self):
        cid, image = "b"*64, "sha256:"+"a"*64
        binding = '{"521/tcp":[{"HostIp":"127.0.0.1","HostPort":""}]}'
        with tempfile.TemporaryDirectory() as temp, patch.object(deploy,"STORE",Path(temp)), patch.object(deploy,"engine",return_value="Ready"), patch.object(deploy.Container,"follow"):
            app = deploy.Container("demo",dict(repo="example",internal=521,cid=cid,image=image),print)
            with patch.object(deploy,"command",side_effect=[cid+" created",image+" "+binding,"c"*64,"","127.0.0.1:51000"]) as calls:
                app.execute("start")
                self.assertEqual(app.state,"Running")
                self.assertEqual([c.args[1] for c in calls.call_args_list],["ps","inspect","create","start","port"])
                self.assertIn("127.0.0.1:"+str(app.config["host_port"])+":521",calls.call_args_list[2].args)

if __name__ == "__main__":
    unittest.main()

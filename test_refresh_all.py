import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import refresh_all as r


class RefreshChecks(unittest.TestCase):
    def test_overlapping_processes(self):
        # Real child process, not a second lock handle in the same process.
        import subprocess,sys
        with tempfile.TemporaryDirectory(dir=r.d.ROOT/'data') as directory:
            lock=Path(directory)/'lock'
            with r.single_run(lock):
                script='from pathlib import Path; from refresh_all import single_run;\nwith single_run(Path('+repr(str(lock))+')): pass'
                child=subprocess.run([sys.executable,'-c',script],capture_output=True,text=True)
                self.assertNotEqual(child.returncode,0)
                self.assertIn('Overlap',child.stderr)
            with r.single_run(lock):pass

    def test_unavailable_database_is_reported(self):
        with patch.object(r.d,'connect',side_effect=RuntimeError('Database offline')),patch.object(r,'save_report') as save:
            self.assertEqual(r.main(['--offline']),2)
            self.assertEqual(save.call_args[0][0]['status'],'failed')

    def test_no_source_activation_in_discovery_mode(self):
        args=r.discovery.arguments(['--expand-network','--registry-only'])
        self.assertTrue(args.registry_only)
        self.assertTrue(args.expand_network)
        # It remains opt-in; routine code does not call discovery.execute.
        with patch.object(r.d,'connect',side_effect=RuntimeError('offline')),patch.object(r,'save_report'),patch.object(r.discovery,'execute') as execute:
            r.main(['--offline']);execute.assert_not_called()


if __name__=='__main__':unittest.main()

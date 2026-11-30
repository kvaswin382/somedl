import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

spec=importlib.util.spec_from_file_location('mdns_setup',Path(__file__).resolve().parents[1]/'setup-local.py')
setup=importlib.util.module_from_spec(spec);spec.loader.exec_module(setup)

class RepairTests(unittest.TestCase):
    def test_config_idempotent_and_preserves_unrelated_options(self):
        old='[server]\nhost-name=old\nallow-interfaces=wlan0\nuse-ipv6=yes\n[reflector]\nenable-reflector=no\n'
        new=setup.avahi_config(old,'eth0')
        self.assertEqual(new.count('allow-interfaces='),1)
        self.assertIn('allow-interfaces=eth0',new)
        self.assertIn('use-ipv6=yes',new)
        self.assertIn('enable-reflector=no',new)
        self.assertEqual(new,setup.avahi_config(new,'eth0'))
        self.assertEqual(new,setup.avahi_config(new))
        with self.assertRaises(ValueError):setup.avahi_config(old,'eth0\nhost-name=bad')
        with self.assertRaises(ValueError):setup.avahi_config('[server]\ndeny-interfaces=eth0\n','eth0')

    def repair(self,advertised='zed.local',fail=False):
        with tempfile.TemporaryDirectory() as folder:
            config=Path(folder)/'avahi-daemon.conf';original='[server]\nhost-name=zed\n';config.write_text(original)
            result=subprocess.CompletedProcess([],0,'s "'+advertised+'"\n','')
            with patch.object(setup,'AVAHI',config),patch.object(setup.socket,'if_nameindex',return_value=[(2,'eth0')]),patch.object(setup.time,'sleep'),patch.object(setup.subprocess,'run',return_value=result) as run:
                if fail:run.side_effect=[subprocess.CalledProcessError(1,['systemctl']),result]
                if fail or advertised!='zed.local':
                    with self.assertRaises((RuntimeError,subprocess.CalledProcessError)):setup.repair_mdns('eth0')
                else:setup.repair_mdns('eth0')
                self.assertEqual(config.with_name('avahi-daemon.conf.zedair-before-mdns-repair').read_text(),original)
                if fail:self.assertEqual(config.read_text(),original)
                else:self.assertIn('allow-interfaces=eth0',config.read_text())
                for call in run.call_args_list:
                    command=call.args[0]
                    self.assertNotIn('zedair',command)
                    self.assertNotIn('stop',command)
                    self.assertNotIn('apt-get',command)
    def test_repair_does_not_restart_app_or_network(self):self.repair()
    def test_conflict_is_not_reported_as_success(self):self.repair('zed-2.local')
    def test_restart_failure_restores_config(self):self.repair(fail=True)
    def test_unknown_interface_refused_before_writes(self):
        with patch.object(setup.socket,'if_nameindex',return_value=[]),patch.object(setup,'AVAHI') as config:
            with self.assertRaises(ValueError):setup.repair_mdns('missing')
            config.write_text.assert_not_called()

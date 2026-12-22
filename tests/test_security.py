import json
from pathlib import Path
import socket
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from fixtures import configuration
from thingslocal.provision import pair
from thingslocal.security import verify_certificate, verify_route
from thingslocal.settings import runtime_config


class CertificateTests(unittest.TestCase):
    """A self-signed certificate stands in for any root the appliances do not trust."""

    def setUp(self):
        folder=tempfile.TemporaryDirectory();self.addCleanup(folder.cleanup)
        self.folder=Path(folder.name);self.config=configuration()
        cert,key=self.folder/'server.crt',self.folder/'server.key'
        host=self.config['broker']['hostname']
        subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-days','2',
                        '-subj','/CN='+host,'-addext','subjectAltName=DNS:'+host,
                        '-keyout',str(key),'-out',str(cert)],check=True,capture_output=True)
        self.config['broker'].update(certificate=str(cert),private_key=str(key),trusted_ca=str(cert))

    def test_other_roots_are_rejected_even_if_the_config_trusts_them(self):
        with self.assertRaisesRegex(ValueError,'DigiCert Global Root G2'):verify_certificate(self.config)

    def test_a_chain_to_the_bundled_root_is_accepted(self):
        (self.folder/'data').mkdir()
        (self.folder/'data/DigiCertGlobalRootG2.pem').write_text((self.folder/'server.crt').read_text())
        del self.config['broker']['trusted_ca']
        with patch('thingslocal.security.files',return_value=self.folder):
            self.assertRegex(verify_certificate(self.config)[1],r'^\d{4}-')

    def test_pair_refuses_other_roots_before_touching_the_network(self):
        device=self.config['devices'][0];(self.folder/'setup-material').mkdir()
        (self.folder/'setup-material'/(device['id']+'.json')).write_text(json.dumps({'identity':device['identity']}))
        with patch('thingslocal.provision.verify_route') as route, \
                patch('thingslocal.provision.network_select.backend') as backend:
            with self.assertRaisesRegex(ValueError,'DigiCert Global Root G2'):
                pair(self.folder,self.config,device)
        route.assert_not_called();backend.assert_not_called()

    def test_the_runtime_config_carries_no_other_root(self):
        self.assertNotIn('trusted_ca',runtime_config(self.config)['broker'])


class RoutingTests(unittest.TestCase):
    def test_public_or_additional_ipv6_record_is_rejected_before_connection(self):
        config=configuration();ip=config['broker']['lan_ip'];port=8883
        addresses=[(socket.AF_INET,socket.SOCK_STREAM,6,'',(ip,port)),
                   (socket.AF_INET6,socket.SOCK_STREAM,6,'',('2001:db8::123',port,0,0))]
        with patch('thingslocal.security.socket.getaddrinfo',return_value=addresses), \
                patch('thingslocal.security.socket.create_connection') as connect:
            with self.assertRaises(ValueError):verify_route(config)
            connect.assert_not_called()

    def test_only_selected_private_ipv4_is_accepted(self):
        config=configuration();ip=config['broker']['lan_ip']
        with patch('thingslocal.security.socket.getaddrinfo',return_value=[
                (socket.AF_INET,socket.SOCK_STREAM,6,'',(ip,8883))]), \
                patch('thingslocal.security.socket.create_connection'):
            self.assertEqual(verify_route(config),'ssl://bridge.example.test:8883')

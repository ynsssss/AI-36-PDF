import io
import json
import unittest
from unittest.mock import patch

from ai36_pdf.openrouter import OpenRouterClient, OpenRouterConfig


class ProviderAuditTests(unittest.TestCase):
    def test_success_records_response_identity_without_credentials_or_source(self):
        client=OpenRouterClient(OpenRouterConfig('private-test-key','requested','https://openrouter.ai/api/v1',30))
        envelope={'id':'gen-test','model':'actual-model','provider':'upstream',
            'usage':{'prompt_tokens':10,'completion_tokens':20,'total_tokens':30,'cost':0.001},
            'choices':[{'message':{'content':json.dumps({'suggestions':[],'unresolved_questions':[]})}}]}
        with patch('ai36_pdf.openrouter.urlopen',return_value=io.BytesIO(json.dumps(envelope).encode())):
            client.complete_json([{'role':'user','content':'private source'}])
        self.assertEqual(client.last_response_metadata['response_model'],'actual-model')
        self.assertEqual(client.last_response_metadata['request_id'],'gen-test')
        self.assertNotIn('private',json.dumps(client.last_response_metadata))


if __name__=='__main__':
    unittest.main()

"""Verify compiled ARM contracts, not Bicep source formatting."""
import importlib.util
import json
import os
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('parameters', 'scripts/azure-parameters.py')
parameters = importlib.util.module_from_spec(spec)
spec.loader.exec_module(parameters)


class DeploymentContracts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(os.environ.get('COMPILED_INFRA', '/compiled'))
        cls.bootstrap = json.loads((root / 'bootstrap.json').read_text())
        cls.apps = json.loads((root / 'apps.json').read_text())

    def resource(self, template, kind):
        resources = template['resources']
        if isinstance(resources, dict):
            resources = resources.values()
        return next(r for r in resources if r['type'] == kind)

    def test_consumption_environment_uses_delegated_vnet(self):
        env = self.resource(self.bootstrap, 'Microsoft.App/managedEnvironments')['properties']
        self.assertEqual(env['workloadProfiles'], [{'name': 'Consumption', 'workloadProfileType': 'Consumption'}])
        self.assertFalse(env['vnetConfiguration']['internal'])
        network = self.resource(self.bootstrap, 'Microsoft.Network/virtualNetworks')['properties']
        subnet = network['subnets'][0]['properties']
        self.assertEqual(subnet['delegations'][0]['properties']['serviceName'], 'Microsoft.App/environments')
        self.assertIn('natGateway', subnet)

    def test_single_static_nat_public_ip(self):
        ips = [r for r in self.bootstrap['resources'] if r['type'] == 'Microsoft.Network/publicIPAddresses']
        self.assertEqual(len(ips), 1)
        self.assertEqual(ips[0]['sku']['name'], 'Standard')
        self.assertEqual(ips[0]['properties']['publicIPAllocationMethod'], 'Static')
        nat = self.resource(self.bootstrap, 'Microsoft.Network/natGateways')
        self.assertEqual(len(nat['properties']['publicIpAddresses']), 1)

    def test_postgres_has_no_public_access_or_firewall_exception(self):
        postgres = self.resource(self.bootstrap, 'Microsoft.DBforPostgreSQL/flexibleServers')
        self.assertEqual(postgres['properties']['network']['publicNetworkAccess'], 'Disabled')
        self.assertIn('delegatedSubnetResourceId', postgres['properties']['network'])
        self.assertFalse(any('/firewallRules' in r['type'] for r in self.bootstrap['resources']))

    def test_contributor_does_not_create_role_assignments(self):
        for template in (self.bootstrap, self.apps):
            self.assertNotIn('Microsoft.Authorization/roleAssignments', json.dumps(template))
        acr = self.resource(self.bootstrap, 'Microsoft.ContainerRegistry/registries')
        self.assertFalse(acr['properties']['adminUserEnabled'])

    def test_complete_stack_and_only_one_public_app(self):
        specs = self.apps['variables']['specs']
        self.assertEqual({s['name'] for s in specs}, {
            'policy', 'document', 'operaton', 'case', 'bas', 'assessment', 'workflow',
            'address', 'structuring', 'impairment', 'pipeline-mock', 'status', 'kong',
            'frontend', 'keycloak', 's3'})
        self.assertEqual([s['name'] for s in specs if s['external']], ['frontend'])
        for name in ('policy', 'document', 'case', 'assessment', 'frontend', 'keycloak'):
            self.assertEqual(next(s for s in specs if s['name'] == name)['minReplicas'], 0)

    def test_workflow_scales_on_kafka_lag_and_pending_retries(self):
        mode = self.apps['parameters']['kafkaScalingMode']
        self.assertEqual(mode['defaultValue'], 'all')
        self.assertEqual(set(mode['allowedValues']), {'always-on', 'workflow', 'all'})
        variables = self.apps['variables']
        workflow = next(s for s in variables['specs'] if s['name'] == 'workflow')
        self.assertEqual(workflow['minReplicas'], "[if(variables('workflowOnDemand'), 0, 1)]")
        self.assertEqual(variables['kafkaScaleRulesByApp']['workflow'],
                         "[if(variables('workflowOnDemand'), variables('workflowScaleRules'), createArray())]")
        kafka, pending = variables['workflowScaleRules']
        self.assertIn("'application.submitted', 'workflow-start-submissions'", kafka)
        self.assertIn("'workflow', format('SELECT EXISTS", pending)
        self.assertIn('workflow_receipts WHERE completed_at IS NULL AND attempts <', pending)
        self.assertIn("variables('workflowMaxAttempts')", pending)
        self.assertIn({'name': 'WORKFLOW_MAX_ATTEMPTS', 'value': "[string(variables('workflowMaxAttempts'))]"},
                      workflow['env'])

        functions = self.apps['functions'][0]['members']
        kafka_rule = functions['kafkaRule']['output']['value']['custom']
        self.assertEqual(kafka_rule['type'], 'kafka')
        self.assertEqual(kafka_rule['metadata']['offsetResetPolicy'], 'earliest')
        self.assertEqual(kafka_rule['metadata']['activationLagThreshold'], '0')
        self.assertEqual(kafka_rule['metadata']['tls'], 'enable')
        self.assertEqual(kafka_rule['metadata']['sasl'], 'plaintext')
        self.assertEqual({auth['secretRef'] for auth in kafka_rule['auth']}, set(variables['kafkaScaleSecrets']))
        database_rule = functions['pendingWorkRule']['output']['value']['custom']
        self.assertEqual(database_rule['type'], 'postgresql')
        self.assertEqual(database_rule['metadata']['sslmode'], 'require')
        self.assertEqual(database_rule['auth'], [{'triggerParameter': 'password', 'secretRef': 'db-password'}])

    def test_bas_and_status_have_opt_in_consumer_rules(self):
        variables = self.apps['variables']
        for name in ('bas', 'status'):
            app = next(spec for spec in variables['specs'] if spec['name'] == name)
            self.assertEqual(app['minReplicas'], "[if(variables('allConsumersOnDemand'), 0, 1)]")
            rule = variables['kafkaScaleRulesByApp'][name]
            self.assertEqual(rule, f"[if(variables('allConsumersOnDemand'), variables('{name}ScaleRules'), createArray())]")
        submission, document, pending = variables['basScaleRules']
        self.assertIn("'application.submitted', 'bas-submissions'", submission)
        self.assertIn("'document.received', 'bas-document-receipts'", document)
        self.assertIn("'bas', variables(", pending)
        self.assertIn("'application.status.changed', 'administrative-support-mock'", variables['statusScaleRules'][0])

    def test_documents_use_stateless_s3_gateway_and_managed_blob(self):
        specs = self.apps['variables']['specs']
        s3 = next(s for s in specs if s['name'] == 's3')
        self.assertEqual(s3['minReplicas'], 1)
        self.assertEqual(s3['volumes'], [])
        self.assertEqual(s3['volumeMounts'], [])
        self.assertIn('andrewgaul/s3proxy:4.1.1@sha256:', s3['image'])
        config = {e['name']: e for e in s3['env']}
        self.assertEqual(config['JCLOUDS_PROVIDER']['value'], 'azureblob')
        self.assertIn('.blob.', config['JCLOUDS_ENDPOINT']['value'])
        self.assertIn('suffixes.storage', config['JCLOUDS_ENDPOINT']['value'])
        self.assertEqual(config['JCLOUDS_CREDENTIAL']['secretRef'], 'blob-account-key')
        self.assertFalse(any('/fileServices' in r['type'] for r in self.bootstrap['resources']))
        container = self.resource(self.bootstrap, 'Microsoft.Storage/storageAccounts/blobServices/containers')
        self.assertEqual(container['properties']['publicAccess'], 'None')
        document = next(s for s in specs if s['name'] == 'document')
        endpoint = next(e['value'] for e in document['env'] if e['name'] == 'S3_ENDPOINT')
        self.assertNotIn('blob.core.windows.net', endpoint)
        self.assertIn('s3', endpoint)

    def test_identity_provider_persists_and_has_no_baked_passwords(self):
        keycloak = next(s for s in self.apps['variables']['specs'] if s['name'] == 'keycloak')
        self.assertEqual(next(e['value'] for e in keycloak['env'] if e['name'] == 'KC_DB'), 'postgres')
        self.assertEqual(keycloak['volumes'][0]['storageType'], 'Secret')
        self.assertNotIn('ciz-test-only', json.dumps(self.apps['variables']['realm']))
        self.assertEqual(self.apps['parameters']['demoUserPassword']['type'], 'securestring')

    def test_ocr_adapter_has_required_pipeline_configuration(self):
        adapter = next(s for s in self.apps['variables']['specs'] if s['name'] == 'structuring')
        env = {e['name']: e['value'] for e in adapter['env']}
        self.assertEqual(env['PIPELINE_CONFIG_JSON'], "[variables('basOcrPipelineConfig')]")
        config = json.loads(self.apps['variables']['basOcrPipelineConfig'])
        self.assertEqual(config['ocr'], {'enabled': True, 'backend': 'hybrid_paddle', 'service_mode': 'remote'})
        self.assertTrue(config['units']['enabled'])
        for stage in ('subdocuments', 'subdoc_review', 'metadata', 'client_validation', 'classification',
                      'clinical_tags', 'bsn', 'subtypes', 'subtype_metadata_extractor',
                      'subtype_summarizer', 'llm_judge', 'signature_detection'):
            self.assertFalse(config[stage]['enabled'], stage)
        self.assertEqual(env['PIPELINE_MOCK'], 'false')
        self.assertEqual(env['PIPELINE_VERSION'], 'a18b0c9-bas-ocr')
        pipeline = next(s for s in self.apps['variables']['specs'] if s['name'] == 'pipeline-mock')
        pipeline_env = {e['name']: e for e in pipeline['env']}
        self.assertIn('pipeline-mock', pipeline['image'])
        self.assertIn('imageTag', pipeline['image'])
        self.assertEqual(pipeline['minReplicas'], 1)
        self.assertEqual(pipeline['cpu'], '0.75')
        self.assertEqual(pipeline['memory'], '1.5Gi')
        self.assertEqual(pipeline['secretNames'], [])
        self.assertEqual(pipeline_env['PIPELINE_MODEL_BACKEND']['value'], 'local')
        self.assertEqual(pipeline_env['OCR_MODE']['value'], 'remote')
        self.assertEqual(pipeline_env['OCR_REMOTE_BASE_URL']['value'], "[parameters('ocrRemoteBaseUrl')]")
        self.assertEqual(self.apps['parameters']['ocrRemoteBaseUrl']['defaultValue'], '')
        self.assertNotIn('openai', json.dumps(self.apps).lower())
        self.assertFalse(any(name.startswith('CLOUD_LLM_') for name in pipeline_env))

    def test_case_clients_allow_consumption_cold_starts(self):
        case = next(s for s in self.apps['variables']['specs'] if s['name'] == 'case')
        env = {e['name']: e['value'] for e in case['env']}
        self.assertEqual(env['QUARKUS_REST_CLIENT_ASSESSMENT_API_READ_TIMEOUT'], '45000')
        self.assertEqual(env['QUARKUS_REST_CLIENT_BAS_API_READ_TIMEOUT'], '45000')
        self.assertEqual(env['DOCUMENT_READ_TIMEOUT_MS'], '45000')
        self.assertEqual(env['OPERATON_READ_TIMEOUT_MS'], '30000')

    def test_sensitive_parameters_are_secure(self):
        for name in ('registryPassword', 'postgresAdminPassword', 's3ProxyPassword', 'demoUserPassword',
                     'keycloakAdminPassword'):
            self.assertEqual(self.apps['parameters'][name]['type'], 'securestring')

    def test_nested_deployments_keep_app_credentials_secure(self):
        module = self.resource(self.apps, 'Microsoft.Resources/deployments')
        nested = module['properties']['template']
        self.assertEqual(nested['parameters']['appSecrets']['type'].lower(), 'secureobject')

    def test_missing_configuration_fails_without_echoing_secrets(self):
        env = dict(AZURE_CLIENT_ID='client', AZURE_SUFFIX='cizdev42',
                   POSTGRES_ADMIN_PASSWORD='secret-value-hidden-123456', S3_PROXY_PASSWORD='another-hidden-value-123456',
                   DEMO_USER_PASSWORD='demo-secret-hidden-123456', KEYCLOAK_ADMIN_PASSWORD='admin-hidden-value-123456',
                   PIPELINE_GITHUB_TOKEN='github-token-hidden')
        self.assertEqual(parameters.parameters('bootstrap', env)['parameters']['suffix']['value'], 'cizdev42')
        del env['DEMO_USER_PASSWORD']
        with self.assertRaisesRegex(ValueError, '^Missing repository secret: DEMO_USER_PASSWORD$'):
            parameters.parameters('bootstrap', env)
        env['DEMO_USER_PASSWORD'] = 'short'
        with self.assertRaisesRegex(ValueError, '^DEMO_USER_PASSWORD must have at least 20 characters and no newlines$'):
            parameters.parameters('bootstrap', env)
        env['DEMO_USER_PASSWORD'] = 'demo-secret-hidden-123456'
        del env['PIPELINE_GITHUB_TOKEN']
        with self.assertRaisesRegex(ValueError, '^Missing repository secret: PIPELINE_GITHUB_TOKEN$'):
            parameters.parameters('apps', env)

    def test_azure_accepts_an_optional_https_ocr_origin(self):
        env = dict(AZURE_CLIENT_ID='client', AZURE_SUFFIX='cizdev42',
                   POSTGRES_ADMIN_PASSWORD='postgres-password-for-tests',
                   S3_PROXY_PASSWORD='storage-password-for-tests',
                   DEMO_USER_PASSWORD='demo-password-for-tests',
                   KEYCLOAK_ADMIN_PASSWORD='keycloak-password-for-tests',
                   PIPELINE_GITHUB_TOKEN='build-token', REGISTRY_PASSWORD='pull-token',
                   DEFAULT_DOMAIN='example.invalid', IMAGE_TAG='test')
        values = parameters.parameters('apps', env)['parameters']
        self.assertEqual(values['kafkaScalingMode']['value'], 'all')
        self.assertEqual(parameters.parameters('apps', env | {'AZURE_KAFKA_SCALING': 'workflow'})
                         ['parameters']['kafkaScalingMode']['value'], 'workflow')
        self.assertEqual(parameters.parameters('apps', env | {'AZURE_KAFKA_SCALING': 'always-on'})
                         ['parameters']['kafkaScalingMode']['value'], 'always-on')
        with self.assertRaisesRegex(ValueError, '^AZURE_KAFKA_SCALING must be always-on, workflow, or all$'):
            parameters.parameters('apps', env | {'AZURE_KAFKA_SCALING': 'invalid'})
        self.assertNotIn('openAiApiKey', values)
        self.assertNotIn('ocrRemoteBaseUrl', values)
        env['OCR_REMOTE_BASE_URL'] = 'https://ocr.example.invalid/'
        self.assertEqual(parameters.parameters('apps', env)['parameters']['ocrRemoteBaseUrl']['value'],
                         'https://ocr.example.invalid')
        env['OCR_REMOTE_BASE_URL'] = 'https://token@example.invalid'
        with self.assertRaisesRegex(ValueError, '^OCR_REMOTE_BASE_URL must be an HTTPS origin'):
            parameters.parameters('validate', env)


if __name__ == '__main__':
    unittest.main()

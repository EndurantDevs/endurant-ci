"""Exercise hosted artifact placement and exact-image cleanup without services."""

import ast
import asyncio
import base64
import hashlib
import json
import os
import py_compile
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from importlib import metadata
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import yaml

ROOT = Path(__file__).resolve().parents[1]
CHECK_FUNCTIONS = (ROOT / "scripts/healthcare/check").read_text().rsplit("\ncase ", 1)[0]


def bash_script(*, input, **options):
    """Bash reads a piped script one byte at a time, and a file in blocks."""
    with tempfile.TemporaryFile() as script:
        script.write(input.encode() if isinstance(input, str) else input)
        script.seek(0)
        return subprocess.run(["bash", "-eu"], stdin=script, **options)


IMAGE_VALIDATORS = (
    "scripts/smoke/provider_directory_runtime_contract.py",
    "scripts/research/provider_directory_coverage_audit.py",
    "scripts/research/provider_directory_fhir_harness.py",
    "scripts/devops/ptg2_strict_v3_cutover_ready.py",
)
REQUIRED_IMPORT_NATIVE_TESTS = (
    "tests/test_custom_import_snowflake_statement_snapshot_postgres.py",
    "tests/test_custom_import_identical_children_postgres.py",
    "tests/test_custom_import_grouped_child_read_postgres.py",
)
PROVIDER_CANDIDATE_TESTS = (
    "tests/test_practitioner_migration_boundaries_postgres.py",
    "tests/test_practitioner_online_migration_postgres.py",
    "tests/test_practitioner_publication_candidates_postgres.py",
    "tests/test_practitioner_set_validation_postgres.py",
    "tests/test_provider_dataset_candidates_postgres.py",
    "tests/test_provider_dataset_online_postgres.py",
    "tests/test_provider_directory_rooted_graph_bulk_postgres.py",
    "tests/test_provider_materialization_set_validation_postgres.py",
    "tests/test_rooted_graph_online_migration_postgres.py",
)
CUSTOM_IMPORT_VERIFICATION_CAPABILITIES = tuple(
    (
        f"alembic/versions/{revision}_{name}.py",
        f"tests/test_{name}.py",
        f"tests/test_{name}_postgres.py",
    )
    for revision, name in (
        ("20261020150000", "custom_import_staged_verification"),
        ("20261020180000", "custom_import_verification_arms"),
        ("20261020190000", "custom_import_verification_root_ranges"),
        ("20261020200000", "custom_import_manual_acceptance"),
    )
)
CUSTOM_IMPORT_REJECTION_CAPABILITY = (
    "process/custom_import/rejection_evidence.py",
    "tests/test_custom_import_rejection_evidence.py",
    "tests/test_custom_import_rejection_evidence_postgres.py",
)
CUSTOM_IMPORT_SNAPSHOT_READ_TESTS = (
    "tests/test_custom_import_snapshot_storage_postgres.py",
    "tests/test_custom_import_snapshot_reads_postgres.py",
    "tests/test_custom_import_source_homes_postgres.py",
    "tests/test_custom_import_retained_homes_postgres.py",
    "tests/test_custom_import_revision_home_postgres.py",
)


def write_snapshot_sharder(source):
    path = source / "scripts/ci/shard_pytest_nodeids.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        'def collect_nodeids(paths):\n'
        '    return sorted(path + "::test_native" for path in paths)\n'
        'def select_nodeids(nodeids, *, shard_count, shard_index):\n'
        '    return nodeids[shard_index::shard_count]\n'
        'def write_nodeids(output, nodeids):\n'
        '    output.write_text("".join(nodeid + "\\n" for nodeid in nodeids))\n'
    )


CUSTOM_IMPORT_BULK_NATIVE_TESTS = (
    "tests/test_custom_import_bulk_snapshot_writers_postgres.py",
    "tests/test_custom_import_legacy_snapshot_writers_postgres.py",
    "tests/test_custom_import_materialization_set_postgres.py",
    "tests/test_custom_import_writer_cutover_postgres.py",
    "tests/test_custom_import_build_counts_postgres.py",
    "tests/test_custom_import_bulk_cutover_reads_postgres.py",
)
REGISTRY_SOURCE_CUSTODY_TESTS = (
    "tests/test_network_cms_registry_source_pair_postgres.py",
    "tests/test_network_cms_registry_complete_publication_postgres.py",
    "tests/test_network_registry_cms_prepared_pair_postgres.py",
    "tests/test_network_registry_cms_prepared_cleanup_postgres.py",
    "tests/test_network_registry_cms_source_transaction_postgres.py",
    "tests/test_network_registry_cms_capture_lock_postgres.py",
    "tests/test_cms_publication_source_session_postgres.py",
    "tests/test_provider_directory_cms_applied_archive_readiness_postgres.py",
)
REGISTRY_REQUIRED_TARGET_TESTS = (
    "tests/test_registry_required_target_store_postgres.py",
    "tests/test_registry_required_target_review_store_postgres.py",
    "tests/test_registry_required_target_coverage_postgres.py",
)
REGISTRY_PREPARATION_CAPABILITY = (
    "db/migration_registry_preparation.py",
    "process/registry_migration_preparation.py",
    "tests/test_registry_prepared_migrations_postgres.py",
)
REGISTRY_PREPARATION_DEPENDENCIES = (
    "process/registry_management_permissions.py",
    "tests/test_registry_management_permissions_postgres.py",
    "tests/test_manual_provider_identity_store_postgres.py",
    "tests/test_network_serving_schema_postgres.py",
    "tests/test_registry_approval_store_postgres.py",
)
REGISTRY_CUSTODY_CAPABILITY = (
    "db/migration_network_candidate_custody.py",
    "process/registry_candidate_custody_preparation.py",
    "tests/test_registry_candidate_custody_migration_postgres.py",
)
REGISTRY_CUSTODY_DEPENDENCIES = (
    *REGISTRY_PREPARATION_CAPABILITY,
    *REGISTRY_PREPARATION_DEPENDENCIES,
    "alembic/versions/20261018011000_network_candidate_custody.py",
)
REGISTRY_ADDRESS_EQUIVALENCE_TEST = "tests/test_network_cms_registry_address_equivalence_postgres.py"
REGISTRY_PTG_SCOPE_TESTS = (
    "tests/test_registry_ptg_graph_reader_postgres.py",
    "tests/test_registry_ptg_scope_engine_postgres.py",
)
REGISTRY_PTG_SCOPE_CAPABILITY = (
    *REGISTRY_PTG_SCOPE_TESTS,
    "tests/test_registry_ptg_cohort_authority_postgres.py",
    "process/registry_ptg_cohort_authority.py",
    "process/registry_ptg_graph_reader.py",
    "process/registry_ptg_producer_scope.py",
    "process/registry_ptg_scope_engine.py",
    "process/registry_ptg_scope_runtime.py",
    "process/registry_company_approval_fence.py",
    "process/registry_approval_store.py",
    "alembic/versions/20261009010000_registry_ptg_producer_scope.py",
    "support/ptg2_scanner/Cargo.toml", "support/ptg2_scanner/Cargo.lock",
    "support/ptg2_scanner/pyproject.toml", "support/ptg2_scanner/src/lib.rs",
    "support/ptg2_scanner/src/registry_ptg_graph_witness.rs",
    "support/ptg2_scanner/src/registry_ptg_graph_python.rs",
    "tests/test_result_archive_published_authority_postgres.py",
    "tests/ptg_frozen_test_support.py", "tests/ptg2_tax_identity_source_projection_fixture.py",
)

REGISTRY_PTG_OFFICE_TEST = "tests/test_registry_ptg_office_capture_postgres.py"
REGISTRY_PTG_OFFICE_WITNESS_TEST = "tests/test_registry_ptg_office_witness_postgres.py"
REGISTRY_PTG_OFFICE_SOURCES = (
    "process/registry_ptg_office_capture.py",
    "process/registry_ptg_office_witness.py",
    "tests/test_registry_ptg_office_capture.py",
    "tests/test_registry_ptg_office_witness.py",
    REGISTRY_PTG_OFFICE_TEST,
    "support/ptg2_scanner/src/registry_ptg_capture_input.rs",
    "support/ptg2_scanner/tests/registry_ptg_capture_input.rs",
)
REGISTRY_PTG_OFFICE_CAPABILITY = (
    *REGISTRY_PTG_OFFICE_SOURCES,
    "support/ptg2_scanner/src/network_membership_codec.rs",
    "support/ptg2_scanner/src/npi_identifier.rs",
    "tests/test_network_custom_address_source_postgres.py",
    "tests/test_network_serving_schema_postgres.py",
    "tests/test_registry_approval_store_postgres.py",
    "tests/test_registry_candidate_composition_postgres.py",
    "tests/test_registry_retained_site_adoption_postgres.py",
)
MANUAL_SOURCE_SWAP_CAPABILITY = (
    "tests/registry_manual_source_swap_fixture.py",
    "tests/test_registry_manual_source_swap_postgres.py",
)
MANUAL_SOURCE_SWAP_DEPENDENCIES = (
    "tests/test_company_registry_assertions_postgres.py",
    "tests/reference_family_generation_fixture.py",
    "tests/test_reference_family_result_generation_postgres.py",
    "process/initial.py", "process/attributes.py", "process/ext/utils.py",
    "process/reference_family_result_generation.py", "db/connection.py", "db/models/_legacy.py",
)

CANONICAL_CUTOVER_CAPABILITY = ("tests/test_network_canonical_cutover_postgres.py",)
CANONICAL_CUTOVER_DEPENDENCIES = (
    "api/endpoint/npi.py", "api/network_address_scope.py", "process/network_address_projection.py",
    "process/network_membership_candidate_lifecycle.py", "process/network_membership_copy.py",
    "process/network_membership_pipeline.py", "process/network_serving_read.py",
    "process/provider_directory_projection_stage.py",
    "tests/test_registry_approval_store_postgres.py",
    "tests/test_network_address_read_scope_postgres.py", "tests/test_network_membership_publication_postgres.py",
    "tests/test_network_membership_serving_indexes_postgres.py", "tests/test_network_serving_routes_postgres.py",
    "tests/test_network_serving_schema_postgres.py",
)

COMPANY_ASSERTION_CAPABILITY = (
    "db/models/company_registry_assertions.py", "process/company_registry_assertion_values.py",
    "alembic/versions/20261009020000_company_registry_assertions.py",
    "tests/test_company_registry_assertion_values.py", "tests/test_company_registry_assertion_store.py",
    "tests/test_company_registry_assertions_postgres.py",
)
COMPANY_ASSERTION_DEPENDENCIES = (
    "process/registry_record_store.py", "process/registry_approval_store.py",
    "process/registry_management_permissions.py", "tests/test_result_archive_published_authority_postgres.py",
)
COMPANY_GROUP_CAPABILITY = (
    "process/registry_approved_company_groups.py",
    "alembic/versions/20261011010000_company_registry_group_assertions.py",
    "tests/test_registry_approved_company_groups.py",
)
COMPANY_GROUP_HOST_TESTS = (*COMPANY_ASSERTION_CAPABILITY[3:5], COMPANY_GROUP_CAPABILITY[-1])
COMPANY_GROUP_DEPENDENCIES = (
    *COMPANY_ASSERTION_CAPABILITY, *COMPANY_ASSERTION_DEPENDENCIES,
    "support/ptg2_scanner/src/lib.rs", "support/ptg2_scanner/src/company_group_assertions.rs",
)
NAIC_CAPABILITY = (
    "process/registry_naic_source.py", "tests/registry_naic_fixtures.py",
    "tests/test_registry_naic_source.py", "tests/test_registry_naic_source_native.py",
    "tests/test_registry_naic_source_postgres.py",
)
NAIC_HOST_TESTS = NAIC_CAPABILITY[2:]
NAIC_DEPENDENCIES = (
    "process/registry_naic_identity.py", "process/registry_naic_observations.py",
    "process/registry_source_admission.py",
    "process/registry_source_observation_store.py", "process/registry_identity_materialization.py",
    "tests/test_network_serving_schema_postgres.py", "support/ptg2_scanner/src/lib.rs",
    "support/ptg2_scanner/src/python_registry.rs", "support/ptg2_scanner/src/naic_company_registry.rs",
)

MANUAL_LOCATION_COMMANDS_CAPABILITY = (
    "process/registry_record_store.py", "tests/test_registry_manual_location_commands.py",
)
MANUAL_LOCATION_COMMANDS_DEPENDENCIES = (
    "process/registry_manual_location_bindings.py", "process/ext/address_fast.py", "process/ext/address_canon.py",
    "process/network_membership_copy.py", "db/models/manual_directory_registry.py",
    "tests/test_manual_location_identity_store_postgres.py", "support/ptg2_scanner/src/lib.rs",
)
MANUAL_LOCATION_COMMANDS_HOST_TESTS = MANUAL_LOCATION_COMMANDS_CAPABILITY[-1:]

PUBLICATION_WORKER_CAPABILITY = (
    'process/registry_publication_worker_permissions.py',
    'process/registry_publication_consumer.py',
    'process/registry_publication_authority.py',
    'process/registry_publication_worker.py',
    'tests/test_registry_publication_authority.py',
    'tests/test_registry_publication_worker.py',
    'tests/test_registry_publication_worker_permissions_postgres.py',
    'tests/test_registry_publication_consumer_postgres.py',
)
PUBLICATION_WORKER_DEPENDENCIES = (
    'process/__init__.py',
    'process/network_address_projection.py',
    'process/network_approved_membership_source.py',
    'process/network_custom_address_source.py',
    'process/network_membership_copy.py',
    'process/registry_approval_store.py',
    'process/registry_record_store.py',
    'process/registry_source_observation_store.py',
    'process/registry_source_recipe_composition.py',
    'support/ptg2_scanner/src/lib.rs',
    'support/ptg2_scanner/src/network_membership_codec.rs',
    'process/registry_membership_composition_stage.py',
    'process/registry_source_retention.py',
    'process/registry_candidate_composition.py',
    'process/registry_publication_execution.py',
    'process/registry_publication_queue.py',
    'process/registry_publication_permissions.py',
    'process/registry_management_permissions.py',
    'process/network_membership_writer_closure.py',
    'process/network_membership_candidate_lifecycle.py',
    'process/network_membership_pipeline.py',
    'process/network_serving_read.py',
    'process/registry_ptg_scope_runtime.py',
    'db/models/registry_publication_request.py',
    'tests/test_network_custom_address_source_postgres.py',
    'tests/test_network_serving_schema_postgres.py',
    'tests/test_registry_approval_store_postgres.py',
    'tests/test_registry_publication_execution_postgres.py',
    'tests/test_registry_publication_queue_postgres.py',
    'tests/test_registry_management_permissions_postgres.py',
    'tests/test_registry_candidate_composition_postgres.py',
)
PUBLICATION_WORKER_HOST_TESTS = PUBLICATION_WORKER_CAPABILITY[-2:]
INITIAL_INVENTORY_NATIVE_TEST = "tests/test_registry_initial_inventory_postgres.py"
INITIAL_INVENTORY_SOURCES = {
    "process/registry_publication_queue.py": (
        "def validated_registry_initial_inventory_command(): pass\n"
        "async def enqueue_registry_initial_inventory(): pass\n"
    ),
    "process/registry_publication_execution.py": "async def complete_queued_registry_initial_inventory(): pass\n",
    "process/registry_publication_consumer.py": (
        "async def execute():\n    return await complete_queued_registry_initial_inventory()\n"
    ),
    "process/registry_publication_authority.py": (
        "_PATHS = {'publish_initial_inventory': '/synthetic/authorize'}\n"
        "_COMMAND_VALIDATORS = {'publish_initial_inventory': validated_registry_initial_inventory_command}\n"
    ),
    "api/endpoint/registry_publication.py": "async def queue_initial_inventory(): pass\n",
    INITIAL_INVENTORY_NATIVE_TEST: "def test_initial_inventory(): assert True\n",
}
INITIAL_INVENTORY_DEPENDENCIES = (
    "process/network_bootstrap_sources.py", "process/network_candidate_custody.py",
    "process/network_membership_publication.py", "process/registry_network_catalog_read.py",
    "process/registry_publication_ptg_runtime.py",
)
BENEFIT_PLAN_CAPABILITY = (
    'process/registry_benefit_plan_metadata.py',
    'process/registry_benefit_plan_runtime.py',
    'tests/test_registry_benefit_plan_access_postgres.py',
    'tests/test_registry_benefit_plan_callers_postgres.py',
    'tests/test_registry_benefit_plan_writers_postgres.py',
)
BENEFIT_PLAN_DEPENDENCIES = (
    *PUBLICATION_WORKER_CAPABILITY, *PUBLICATION_WORKER_DEPENDENCIES,
    'process/registry_company_link_validation.py',
    'process/company_network_link_store.py',
    'process/registry_record_store.py',
    'process/registry_approval_store.py',
    'process/registry_manual_undo.py',
    'api/endpoint/registry_management.py',
    'tests/test_registry_benefit_plan_metadata.py',
    'tests/test_company_network_link_store_postgres.py',
    'tests/test_network_serving_schema_postgres.py',
    'tests/test_registry_approval_store_postgres.py',
    'tests/test_registry_company_links_postgres.py',
    'support/ptg2_scanner/src/company_network_assertions.rs',
    'support/ptg2_scanner/src/registry_network_evidence_values.rs',
    'support/ptg2_scanner/tests/company_network_assertions.rs',
)
BENEFIT_PLAN_HOST_TESTS = BENEFIT_PLAN_CAPABILITY[-3:]

PUBLICATION_PTG_RUNTIME_CAPABILITY = (
    'process/registry_publication_ptg_runtime.py',
    'tests/test_registry_publication_ptg_runtime_postgres.py',
)
PUBLICATION_PTG_RUNTIME_DEPENDENCIES = (
    'process/registry_publication_consumer.py',
    'process/registry_publication_worker.py',
    'process/registry_company_approval_fence.py',
    'process/registry_ptg_producer_scope.py',
    'process/registry_ptg_graph_reader.py',
    'process/registry_ptg_office_membership.py',
    'process/registry_ptg_office_witness.py',
    'process/registry_ptg_published_plan_scope.py',
    'process/registry_ptg_office_preparation.py',
    'process/registry_ptg_office_capture.py',
    'process/registry_ptg_office_coordinator.py',
    'process/registry_ptg_office_custody.py',
    'process/registry_ptg_office_preparation_contract.py',
    'process/registry_ptg_office_preparation_producer.py',
    'process/registry_ptg_office_review_contract.py',
    'process/registry_ptg_published_office_scope.py',
    'process/registry_ptg_scope_engine.py',
    'process/registry_source_recipe_store.py',
    'tests/test_registry_ptg_graph_reader_postgres.py',
    'tests/test_registry_ptg_office_capture_postgres.py',
    'tests/test_registry_ptg_office_coordinator_postgres.py',
    'tests/test_registry_ptg_scope_engine_postgres.py',
    'tests/test_registry_ptg_office_witness_postgres.py',
    'tests/test_registry_ptg_office_preparation_postgres.py',
    'tests/test_registry_publication_consumer_postgres.py',
)
PUBLICATION_PTG_RUNTIME_HOST_TESTS = PUBLICATION_PTG_RUNTIME_CAPABILITY[-1:]

PROVIDER_PLAN_CAPABILITY = (
    'process/registry_provider_plan_read.py',
    'tests/test_registry_provider_plan_read.py',
    'tests/test_network_catalog_provider_plan_routes.py',
    'tests/test_registry_provider_plan_read_postgres.py',
    'tests/test_registry_provider_plan_transport_postgres.py',
)
PROVIDER_PLAN_DEPENDENCIES = ('api/endpoint/network_catalog.py',)
PROVIDER_PLAN_HOST_TESTS = ('tests/test_registry_provider_plan_read_postgres.py', 'tests/test_registry_provider_plan_transport_postgres.py')

CMS_PROFILE_CAPABILITY = (
    'api/provider_profile_network_facts.py',
    'tests/test_provider_profile_network_facts.py',
    'tests/test_provider_profile_network_facts_postgres.py',
)
CMS_PROFILE_DEPENDENCIES = ('api/provider_directory_cms_network_scope.py', 'process/network_cms_registry_address_capture.py')
CMS_PROFILE_HOST_TESTS = ('tests/test_provider_profile_network_facts_postgres.py',)

CMS_PROFILE_DIRECTORY_CAPABILITY = (
    'api/provider_profile_cms_resources.py',
    'api/provider_profile_scoped_resources.py',
    'api/provider_profile_scoped_sql.py',
    'api/provider_profile_network_contract.py',
    'api/provider_profile_network_read.py',
    'tests/test_provider_profile_cms_resources.py',
    'tests/test_provider_profile_scoped_resources.py',
    'tests/test_provider_profile_scoped_sql.py',
    'tests/test_provider_profile_network_contract.py',
    'tests/test_provider_profile_network_read.py',
    'tests/test_network_catalog_provider_profile_routes.py',
    'tests/test_provider_profile_cms_resources_postgres.py',
    'tests/test_provider_profile_directory_read_postgres.py',
    'tests/test_registry_provider_profile_transport_postgres.py',
    'tests/test_provider_profile_network_privacy_postgres.py',
)
CMS_PROFILE_DIRECTORY_DEPENDENCIES = (
    'api/provider_profile_network_facts.py',
    'tests/test_provider_profile_network_facts.py',
    'tests/test_provider_profile_network_facts_postgres.py',
    'api/provider_directory_cms_network_scope.py',
    'process/network_cms_registry_address_capture.py',
    'api/endpoint/network_catalog.py',
    'api/endpoint/npi.py',
    'api/provider_profile_snapshot.py',
    'api/provider_profile_cms.py',
    'tests/test_provider_profile_cms.py',
    'tests/test_network_catalog_routes.py',
    'tests/test_provider_directory_cms_resource_batch_postgres.py',
    'api/provider_profile.py',
    'api/provider_profile_states.py',
    'db/connection.py',
    'db/models/system.py',
    'process/provider_directory_cms_serving_receipt.py',
    'process/provider_directory_profile.py',
    'process/sql/provider_directory_profile_evidence.sql',
    'tests/cms_npd_admission_postgres_support.py',
    'tests/test_network_cms_registry_source_pair_postgres.py',
    'tests/cms_registry_recipe_postgres_support.py',
    'tests/test_network_custom_address_source_postgres.py',
    'tests/test_network_serving_schema_postgres.py',
    'tests/test_registry_candidate_composition_postgres.py',
    'tests/test_registry_retained_site_adoption_postgres.py',
    'tests/test_network_fhir_membership_source_postgres.py',
    'tests/test_registry_approval_store_postgres.py',
    'api/provider_directory_entities_contract.py',
    'process/network_address_projection.py',
    'process/network_approved_membership_source.py',
    'process/network_fhir_membership_source.py',
    'process/network_membership_candidate_lifecycle.py',
    'process/network_membership_copy.py',
    'process/network_membership_pipeline.py',
    'process/network_serving_read.py',
    'process/registry_candidate_composition.py',
    'process/registry_record_store.py',
    'process/registry_source_recipe_store.py',
)
CMS_PROFILE_DIRECTORY_HOST_TESTS = (
    'tests/test_provider_profile_cms_resources_postgres.py',
    'tests/test_provider_profile_directory_read_postgres.py',
    'tests/test_registry_provider_profile_transport_postgres.py',
    'tests/test_provider_profile_network_privacy_postgres.py',
)

MANAGED_DETAIL_CAPABILITY = (
    'api/custom_import_provider_detail.py',
    'tests/custom_import_managed_detail_postgres_support.py',
    'tests/test_custom_import_managed_detail_postgres.py',
)
MANAGED_DETAIL_DEPENDENCIES = (
    'api/custom_import_provider_batch.py',
    'api/custom_import_read_http.py',
    'api/provider_batch.py',
    'api/provider_detail_network_contract.py',
    'api/provider_detail_network_read.py',
    'api/provider_detail_network_metadata.py',
    'process/custom_import/publication.py',
    'process/custom_import/storage_layout.py',
    'process/custom_import/read_core.py',
    'process/custom_import/runner.py',
    'tests/custom_import_postgres_support.py',
    'tests/test_custom_import_runner_postgres.py',
    'tests/test_custom_import_snapshot_reads_postgres.py',
    'tests/test_custom_import_read_http.py',
    'tests/test_registry_provider_profile_transport_postgres.py',
)
MANAGED_DETAIL_REQUIRED = (*MANAGED_DETAIL_DEPENDENCIES, *CMS_PROFILE_DIRECTORY_CAPABILITY, *CMS_PROFILE_DIRECTORY_DEPENDENCIES)
MANAGED_DETAIL_HOST_TESTS = ('tests/test_custom_import_managed_detail_postgres.py',)

MANAGED_COLLECTION_CAPABILITY = (
    'api/provider_collection_network_contract.py',
    'api/provider_collection_network_read.py',
    'tests/test_provider_collection_network_contract.py',
    'tests/test_provider_collection_network_read.py',
    'tests/test_registry_provider_collection_routes.py',
    'tests/test_registry_provider_collection_postgres.py',
)
MANAGED_COLLECTION_DEPENDENCIES = (
    'api/provider_detail_network_read.py',
    'api/provider_detail_network_metadata.py',
    'api/provider_profile_snapshot.py',
    'api/endpoint/network_catalog.py',
    'api/endpoint/npi.py',
    'api/provider_batch.py',
    'process/registry_network_catalog_read.py',
    'tests/test_registry_provider_profile_transport_postgres.py',
    'tests/test_provider_profile_network_facts_postgres.py',
    'tests/test_provider_directory_cms_resource_batch_postgres.py',
    'tests/cms_npd_admission_postgres_support.py',
)
MANAGED_COLLECTION_REQUIRED = (*MANAGED_COLLECTION_DEPENDENCIES, *CMS_PROFILE_DIRECTORY_CAPABILITY, *CMS_PROFILE_DIRECTORY_DEPENDENCIES)
MANAGED_COLLECTION_HOST_TESTS = ('tests/test_registry_provider_collection_postgres.py',)

MANAGED_PRICING_SOURCE_CAPABILITY = (
    'api/provider_service_source_policy.py',
    'tests/test_provider_service_source_policy.py',
    'tests/test_provider_service_source_policy_postgres.py',
    'tests/test_plan_pricing_source_policy_postgres.py',
)
MANAGED_PRICING_SOURCE_DEPENDENCIES = (
    'api/network_address_scope.py',
    'api/plan_release_serving.py',
    'db/registry_schema.py',
    'api/plan_pricing_projection_contract.py',
    'api/plan_pricing_projection_read.py',
    'api/plan_pricing_projection_aggregate_read.py',
    'api/plan_pricing_aggregate_pack.py',
    'api/plan_pricing_projection_materialize.py',
    'api/plan_pricing_projection_v3.py',
    'api/plan_pricing_projection_v3_aggregate.py',
    'api/plan_pricing_projection_v3_code.py',
    'api/plan_pricing_projection_v3_work.py',
    'api/plan_pricing_projection_v3_types.py',
    'api/plan_pricing_state_scan.py',
    'api/plan_pricing_state_scan_sql.py',
    'api/plan_pricing_state_scan_contract.py',
    'api/plan_pricing_state_scan_hydration.py',
    'api/ptg2_serving.py',
    'process/network_approved_source_bindings.py',
    'process/ptg_parts/result_archive_source_authority.py',
    'process/ptg_parts/result_archive_published_authority.py',
    'process/registry_catalog_policy.py',
    'process/registry_published_plan_binding_refs.py',
    'process/registry_ptg_published_plan_contract.py',
    'process/registry_ptg_published_plan_scope.py',
    'process/registry_ptg_producer_scope.py',
    'process/network_source_binding_store.py',
    'tests/test_registry_published_plan_binding_refs.py',
    'tests/test_registry_ptg_published_plan.py',
    'tests/test_registry_ptg_scope_engine.py',
    'tests/ptg2_factorized_card_support.py',
    'tests/test_plan_pricing_projection.py',
    'tests/test_plan_release_serving.py',
    'tests/test_plan_pricing_projection_postgres.py',
    'tests/test_plan_pricing_projection_v3_postgres.py',
    'tests/test_plan_pricing_projection_v3_differential_postgres.py',
    'tests/test_ptg2_factorized_card_postgres.py',
    'tests/test_plan_pricing_aggregate_policy.py',
    'tests/test_plan_pricing_projection_policy.py',
    'tests/test_ptg2_factorized_card_policy.py',
    'tests/test_plan_pricing_state_scan_policy.py',
    'api/custom_import_provider_detail.py',
    'api/provider_collection_network_contract.py',
    'api/provider_profile_network_contract.py',
    'alembic/versions/20260825150000_plan_pricing_card_projection.py',
    'alembic/versions/20260828120000_plan_pricing_factorized_projection.py',
    'alembic/versions/20260903160000_plan_pricing_state_scan.py',
)
MANAGED_PRICING_SOURCE_REQUIRED = (
    *MANAGED_PRICING_SOURCE_DEPENDENCIES, *MANAGED_COLLECTION_CAPABILITY, *MANAGED_COLLECTION_REQUIRED,
    *MANAGED_DETAIL_CAPABILITY, *MANAGED_DETAIL_REQUIRED,
)
MANAGED_PRICING_SOURCE_HOST_TESTS = MANAGED_PRICING_SOURCE_CAPABILITY[-2:]

REGISTRY_COMPLETION_CAPABILITY = (
    "process/registry_source_admission_receipt.py",
    "alembic/versions/20261010030000_registry_source_admission_receipt.py",
    "tests/test_registry_source_admission_receipt.py",
    "tests/test_registry_source_admission_receipt_postgres.py",
)
REGISTRY_COMPLETION_DEPENDENCIES = (
    "db/models/registry_evidence.py", "process/registry_source_admission.py",
    "process/registry_source_observation_store.py", "process/registry_management_permissions.py",
    "tests/test_registry_management_permissions_postgres.py", "tests/test_registry_planfinder_admission_postgres.py",
    "tests/test_network_serving_schema_postgres.py",
)
REGISTRY_PRICING_CAPABILITY = ("tests/test_pricing_canonical_network_claims_postgres.py",)
REGISTRY_PRICING_DEPENDENCIES = (
    "api/endpoint/pricing.py", "api/provider_service_scope.py", "api/network_address_scope.py",
    "api/network_provider_read.py", "process/network_serving_read.py",
    "tests/test_pricing_canonical_network_claims.py", "tests/test_pricing_procedure_fast_path.py", "tests/test_pricing_api.py",
    "tests/test_network_address_projection_postgres.py", "tests/test_network_membership_candidate_indexes_postgres.py",
    "tests/test_network_membership_publication_postgres.py", "tests/test_network_membership_serving_indexes_postgres.py",
    "tests/test_network_membership_validation_postgres.py", "tests/test_network_serving_routes_postgres.py",
    "tests/test_network_serving_schema_postgres.py",
)
REGISTRY_OFFICE_CUSTODY_CAPABILITY = (
    "process/registry_ptg_office_custody.py", "tests/test_registry_ptg_office_custody.py",
    "tests/test_registry_ptg_office_custody_postgres.py",
)
REGISTRY_OFFICE_PREPARATION_CAPABILITY = (
    "process/registry_ptg_office_preparation.py", "process/registry_ptg_office_preparation_contract.py",
    "process/registry_ptg_office_preparation_producer.py", "tests/test_registry_ptg_office_preparation.py",
    "tests/test_registry_ptg_office_preparation_api.py", "tests/test_registry_ptg_office_preparation_runtime.py",
    "tests/test_registry_ptg_office_preparation_postgres.py",
)
REGISTRY_OFFICE_CHOICES_CAPABILITY = (
    "process/registry_ptg_graph_payload_read.py", "process/registry_ptg_office_choices.py",
    "tests/test_registry_ptg_office_choices.py", "tests/test_registry_ptg_office_choices_postgres.py",
)
REGISTRY_OFFICE_CHOICES_DEPENDENCIES = (
    "api/control_registry_ptg_scope.py", "api/ptg2_v4_graph.py",
    "process/registry_ptg_graph_reader.py", "tests/test_ptg2_v4_graph.py",
)
REGISTRY_OFFICE_NEW_DEPENDENCIES = (
    "process/registry_ptg_published_provisioning.py", "tests/test_registry_management_permissions_postgres.py",
    "process/registry_ptg_published_plan_scope.py", "process/registry_ptg_published_office_scope.py",
    "process/registry_ptg_office_review_contract.py", "tests/test_registry_site_membership_composition_postgres.py",
)


REGISTRY_SOURCE_REVIEWS_CAPABILITY = (
    "process/registry_ptg_source_reviews.py", "tests/test_registry_ptg_source_reviews.py",
    "tests/test_registry_ptg_source_reviews_transport.py",
)
REGISTRY_SOURCE_REVIEWS_DEPENDENCIES = (
    "process/registry_ptg_published_plan_contract.py", "process/registry_ptg_published_plan_scope.py",
    "process/registry_ptg_published_plan_source.py", "process/registry_ptg_published_provisioning.py",
    "api/control_registry_ptg_scope.py", "tests/test_registry_ptg_published_source.py",
)
REGISTRY_OFFICE_COORDINATOR_CAPABILITY = (
    "process/registry_ptg_office_intent.py", "process/registry_ptg_office_intent_view.py",
    "process/registry_ptg_office_coordinator.py", "process/registry_publication_permissions.py",
    "tests/test_registry_ptg_office_intent.py", "tests/test_registry_ptg_office_intent_view.py",
    "tests/test_registry_ptg_office_intent_runtime.py", "tests/test_registry_ptg_office_coordinator.py",
    "tests/test_registry_publication_permissions.py", "tests/test_registry_ptg_office_intent_postgres.py",
    "tests/test_registry_ptg_office_coordinator_postgres.py", "tests/test_registry_publication_permissions_postgres.py",
    "tests/test_registry_ptg_office_intent_runtime_postgres.py",
)
REGISTRY_OFFICE_COORDINATOR_DEPENDENCIES = (
    *REGISTRY_OFFICE_CUSTODY_CAPABILITY, *REGISTRY_OFFICE_PREPARATION_CAPABILITY,
    *REGISTRY_OFFICE_NEW_DEPENDENCIES, *REGISTRY_SOURCE_REVIEWS_CAPABILITY, *REGISTRY_SOURCE_REVIEWS_DEPENDENCIES,
    "process/registry_publication_queue.py", "process/registry_management_permissions.py",
    "db/models/registry_publication_request.py",
    "tests/test_manual_provider_identity_store_postgres.py",
)

REGISTRY_OFFICE_SELECTION_CAPABILITY = (
    "process/registry_ptg_office_selection.py",
    "tests/registry_ptg_office_selection_postgres_support.py",
    "tests/test_registry_ptg_office_selection.py",
    "tests/test_registry_ptg_office_selection_postgres.py",
)
REGISTRY_OFFICE_SELECTION_DEPENDENCIES = (
    *REGISTRY_OFFICE_COORDINATOR_CAPABILITY, *REGISTRY_OFFICE_COORDINATOR_DEPENDENCIES,
    "process/registry_ptg_source_notifications.py", "process/registry_ptg_source_consumer.py",
    "tests/test_registry_publication_ptg_runtime_postgres.py",
)

REGISTRY_SOURCE_LIFECYCLE_CAPABILITY = (
    "process/registry_cms_source_consumer.py",
    "tests/test_registry_cms_source_consumer.py",
    "process/registry_cms_source_notifications.py",
    "tests/test_registry_cms_source_notifications.py",
    "db/cms_registry_source_pair_slot.py",
    "alembic/versions/20261016010000_cms_registry_source_pair_slot.py",
    "tests/test_cms_registry_source_pair_slot_postgres.py",
    "tests/test_registry_cms_source_consumer_postgres.py",
    "tests/test_registry_cms_source_consumer_initial_postgres.py",
    "tests/test_registry_cms_source_consumer_race_postgres.py",
    "tests/test_registry_cms_source_mixed_postgres.py",
)
REGISTRY_SOURCE_LIFECYCLE_TESTS = (
    "tests/test_cms_registry_source_pair_slot_postgres.py",
    "tests/test_registry_cms_source_consumer_postgres.py",
    "tests/test_registry_cms_source_consumer_initial_postgres.py",
    "tests/test_registry_cms_source_consumer_race_postgres.py",
    "tests/test_registry_cms_source_mixed_postgres.py",
    "tests/test_registry_composition_session_bridge_postgres.py",
)
REGISTRY_SOURCE_LIFECYCLE_DEPENDENCIES = (
    *PUBLICATION_WORKER_CAPABILITY, *PUBLICATION_WORKER_DEPENDENCIES,
    *PUBLICATION_PTG_RUNTIME_CAPABILITY, *PUBLICATION_PTG_RUNTIME_DEPENDENCIES,
    "tests/test_registry_composition_session_bridge_postgres.py",
    "tests/cms_npd_admission_postgres_support.py",
    "tests/cms_registry_recipe_postgres_support.py",
    "tests/cms_registry_complete_publication_postgres_support.py",
    "tests/cms_registry_wal_support.py",
    "tests/registry_candidate_custody_postgres_support.py",
    "tests/test_network_registry_cms_prepared_pair_postgres.py",
    "tests/test_network_cms_registry_source_pair_postgres.py",
    "tests/test_registry_candidate_composition_postgres.py",
    "tests/test_network_custom_address_source_postgres.py",
    "tests/test_network_serving_schema_postgres.py",
    "process/registry_candidate_composition.py",
    "process/network_membership_pipeline.py",
    "process/network_serving_read.py",
    "process/registry_publication_ptg_runtime.py",
    "tests/test_registry_publication_ptg_runtime_postgres.py",
)

PROFILE_MAINTENANCE_CAPABILITY = (
    "process/provider_directory_profile_control_maintenance.py",
    "tests/test_provider_directory_profile_control_maintenance.py",
    "tests/test_provider_directory_profile_control_maintenance_postgres.py",
)
PROFILE_MAINTENANCE_DEPENDENCIES = (
    "process/provider_directory_fhir.py", "process/provider_directory_profile.py",
    "process/provider_directory_profile_capacity_types.py",
    "process/provider_directory_profile_capacity_control_operations.py",
    "process/provider_directory_profile_capacity_control_identity.py", "db/connection.py",
    "tests/provider_directory_profile_artifact_pg_fixtures.py", "tests/provider_directory_profile_delta_test_support.py",
)

REGISTRY_PTG_GRAPH_EXPORTS = (
    "plan_registry_ptg_graph_locator_pages", "plan_registry_ptg_graph_member_pages",
    "verify_registry_ptg_graph_batch",
)

SOURCE_COLUMN_WHEEL_TESTS = (
    "tests/test_custom_import_source_columns.py",
    "tests/test_custom_import_source_column_adapter.py",
    "tests/test_custom_import_source_arrow_pages.py",
)
GRAPH_FRAGMENT_WHEEL_TESTS = (
    "tests/test_custom_import_graph_document_fragments.py",
    "tests/test_custom_import_graph_serial_metadata.py",
)
CATALOG_OBSERVATION_WHEEL_TEST = "tests/test_registry_fhir_catalog_observation_native.py"
PROVIDER_DIRECTORY_ROWS_WHEEL_TEST = "tests/test_provider_directory_rows_native.py"
SOURCE_BOUNDS_SIGNATURE_FIXTURE = '''
import inspect
original_signature = inspect.signature
def fixture_signature(function):
    if function is compiled_function:
        return inspect.Signature([inspect.Parameter(
            "include_preparation_bounds", inspect.Parameter.POSITIONAL_OR_KEYWORD, default=False)])
    return original_signature(function)
inspect.signature = fixture_signature
'''


def _native_wheel_fixture(root, module_source, *, compiled=False):
    """Reuse an installed CPython extension without compiling or installing a wheel."""
    root.mkdir(exist_ok=True)
    module = root / "ptg2_address_canon.py"
    files = [module]
    if compiled:
        from importlib import machinery, util
        for name, function in (("math", "sqrt"), ("_dbm", "open")):
            spec = util.find_spec(name)
            if spec is not None and isinstance(spec.loader, machinery.ExtensionFileLoader):
                extension = root / Path(spec.origin).name
                extension.write_bytes(Path(spec.origin).read_bytes())
                files.append(extension)
                module_source = f"import {name} as compiled_fixture\ncompiled_function = compiled_fixture.{function}\n" + module_source
                break
        else:
            raise AssertionError("a shared CPython extension fixture is required")
    module.write_text(module_source)
    info = root / "ptg2_address_canon-0.1.0.dist-info"
    info.mkdir()
    (info / "METADATA").write_text("Metadata-Version: 2.4\nName: ptg2_address_canon\nVersion: 0.1.0\n")
    (info / "WHEEL").write_text("Wheel-Version: 1.0\nRoot-Is-Purelib: false\n")
    records = []
    for path in files:
        digest = base64.urlsafe_b64encode(hashlib.sha256(path.read_bytes()).digest()).decode().rstrip("=")
        records.append(f"{path.name},sha256={digest},{path.stat().st_size}\n")
    (info / "RECORD").write_text("".join(records))
    return module, info


def _directory_wheel_script():
    """Exercise the real wheel installer while isolating database and compiler processes."""
    return r'''
python() {
  case "$*" in
    '-m maturin build '*)
      printf 'build\t%s\n' "$*" >> "$CALL_LOG"
      [ "$FAIL_STAGE" != build ] || return 17
      touch "${!#}/synthetic.whl" ;;
    *) command python3 "$@" ;;
  esac
}
uv() {
  printf 'uv\t%s\n' "$*" >> "$CALL_LOG"
  [ "$FAIL_STAGE" != install ] || return 17
  touch "$WHEEL_INSTALLED"
}
timeout() {
  test -f "$WHEEL_INSTALLED" || return 23
  printf 'tests\t%s\n' "$*" >> "$CALL_LOG"
}
env() {
  while [[ "$1" = -u || "$1" = *=* ]]; do
    if [ "$1" = -u ]; then shift 2; else shift; fi
  done
  "$@"
}
run_owned_provider_directory_postgres() { shift 2; timeout --foreground 420s python -m pytest -q "$@"; }
run_scoped_archive_postgres() { :; }
run_scoped_archive_postgres_body() { run_scoped_archive_postgres "$@"; }
prepare_debug_rust_binaries() { :; }
wait_for_service() { :; }
prepare_postgres() { :; }
create_test_database() { :; }
drop_test_database() { :; }
createdb() { return 97; }
dropdb() { return 97; }
psql() { return 97; }
require_base_sha() { :; }
run_postgres "$ROUTE_LANE"
'''


def _import_family_environment(root):
    return {
        **os.environ,
        "SOURCE_ROOT": str(root), "CI_ROOT": str(ROOT), "RUNNER_TEMP": str(root),
        "CALL_LOG": str(root / "calls"), "COVERAGE_FILE": str(root / "earlier-coverage"),
        "BASE_COVERAGE": str(root / "earlier-coverage"), "PAIR_ROOT": str(root),
        "PYTHON_BIN": sys.executable, "HLTHPRT_DB_USER": "synthetic",
        "HLTHPRT_DB_PASSWORD": "synthetic",
    }


def _import_family_pair_script():
    return CHECK_FUNCTIONS + r'''
run_scoped_archive_postgres_body() {
  local test_path=$4
  trap 'printf "finished\t%s\n" "$test_path" >> "$CALL_LOG"' EXIT
  printf 'started\t%s\t%s\t%s\n' "$test_path" "$1" "$COVERAGE_FILE" >> "$CALL_LOG"
  touch "$PAIR_ROOT/${test_path##*/}.started"
  while [ ! -f "$PAIR_ROOT/test_custom_import_identical_children_postgres.py.started" ] ||
        [ ! -f "$PAIR_ROOT/test_custom_import_grouped_child_read_postgres.py.started" ]; do sleep 0.01; done
  printf '%s\n' "$test_path" > "$COVERAGE_FILE"
  [ "$test_path" != "$FAILURE_PATH" ] || exit 17
  sleep 0.05
  exit 0
}
timeout() {
  test "$1:$2" = '--foreground:420s'
  shift 2
  "$@"
}
python() {
  test "$#" = 6
  test "${*:1:4}" = '-m coverage combine --append'
  test "$COVERAGE_FILE" = "$BASE_COVERAGE"
  test "$(< "$COVERAGE_FILE")" = earlier
  test "$(grep -c '^finished' "$CALL_LOG")" = 2
  test -f "$5" && test -f "$6"
  printf 'combine\t%s\t%s\t%s\n' "$COVERAGE_FILE" "$5" "$6" >> "$CALL_LOG"
  [ "$COMBINE_STATUS" = 0 ] || return "$COMBINE_STATUS"
  cat "$5" "$6" >> "$COVERAGE_FILE"
  rm -- "$5" "$6"
}
run_import_family_postgres postgresql://synthetic
'''


def _import_family_process_files(root):
    (root / "worker.py").write_text('''
import os
from pathlib import Path
import signal
import sys
import time
name = Path(sys.argv[1]).name
root = Path(os.environ["PAIR_ROOT"])
def finish(_signum, _frame):
    time.sleep(0.1)
    assert Path(os.environ["COVERAGE_FILE"]).parent.is_dir()
    (root / (name + ".finished")).touch()
    sys.exit(0)
signal.signal(signal.SIGTERM, finish)
(root / (name + ".started")).write_text(str(os.getpid()))
while True:
    time.sleep(0.01)
''')
    (root / "runner.py").write_text('''
import importlib.util
import os
from pathlib import Path
import sys
spec = importlib.util.spec_from_file_location("supervisor", sys.argv[1])
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
module.RUN_SECONDS, module.TERM_SECONDS, module.DRAIN_SECONDS = 3, 0.2, 1
sys.exit(module.supervise([sys.executable, str(Path(os.environ["PAIR_ROOT"]) / "worker.py"), sys.argv[3]], sys.argv[2]))
''')


def _import_family_cancellation_script(functions):
    return functions + r'''
create_test_database() { printf 'create\t%s\n' "$1" >> "$CALL_LOG"; }
drop_test_database() {
  local test_path=$(< "$PAIR_ROOT/$1.owner")
  test -f "$PAIR_ROOT/${test_path##*/}.finished"
  printf 'drop\t%s\n' "$1" >> "$CALL_LOG"
}
psql() { :; }
python() {
  test "$1" = "$CI_ROOT/scripts/healthcare/supervise_installed.py"
  printf '%s\n' "$3" > "$PAIR_ROOT/$HLTHPRT_DB_DATABASE.owner"
  exec "$PYTHON_BIN" "$PAIR_ROOT/runner.py" "$@"
}
timeout() { printf 'unexpected combine\n' >> "$CALL_LOG"; return 99; }
run_import_family_postgres postgresql://synthetic
'''


def _import_family_signal_hook(functions, location, signum):
    hook = r'''
    while [ ! -f "$PAIR_ROOT/${test_path##*/}.started" ]; do sleep 0.01; done
    "$PYTHON_BIN" -c 'import os, signal; print("receiver", os.getppid(), flush=True); os.kill(os.getppid(), signal.SIGNAL_NAME)'
'''.replace("SIGNAL_NAME", signum)
    if location == "pair":
        anchor = '    family_test_pids+=("$!")\n'
        hook = hook.replace(
            'while [ ! -f "$PAIR_ROOT/${test_path##*/}.started" ];',
            'while [ ! -f "$PAIR_ROOT/test_custom_import_identical_children_postgres.py.started" ] || '
            '[ ! -f "$PAIR_ROOT/test_custom_import_grouped_child_read_postgres.py.started" ];',
        )
        hook = '    if [[ "$test_path" = *grouped_child_read_postgres.py ]]; then\n' + hook + '    fi\n'
    else:
        anchor = '    wait "$!" || exit "$?"\n'
        hook = hook.replace('${test_path##*/}', '${1##*/}')
    assert functions.count(anchor) == 1
    dispatch = '    family_test_pids+=("$!")\n'
    observation = r'''    printf 'dispatch\t%s\t%s\t%s\n' "$test_path" "$!" "$(/bin/ps -p "$!" -o ppid=)" >> "$CALL_LOG"
'''
    assert functions.count(dispatch) == 1
    functions = functions.replace(dispatch, observation + dispatch)
    return functions.replace(anchor, hook + anchor)


def _stop_import_family_workers(root):
    for receipt in root.glob("*.started"):
        pid = int(receipt.read_text())
        process = subprocess.run(["/bin/ps", "-p", str(pid), "-o", "args="],
                                 capture_output=True, text=True, check=False)
        if str(root / "worker.py") in process.stdout:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def _postgres_preparation_functions():
    body = CHECK_FUNCTIONS.split("prepare_postgres() {", 1)[1].split("<<'PY'\n", 1)[1].split("\nPY\n", 1)[0]
    definitions = [node for node in ast.parse(body).body if isinstance(node, ast.AsyncFunctionDef)]
    namespace = {"os": os, "sys": SimpleNamespace(argv=["-", "1", "0"])}
    exec(compile(ast.Module(body=definitions, type_ignores=[]), "postgres-preparation", "exec"), namespace)
    return namespace


def _ordinary_ci_role():
    return dict(rolcanlogin=True, rolinherit=False, rolsuper=False, rolcreatedb=False, rolcreaterole=False,
                rolreplication=False, rolbypassrls=False, memberships=False)


class HealthcarePublicChecks(unittest.TestCase):
    def test_named_source_cases_require_peer_runtime_without_changing_legacy_selection(self):
        baseline = [
            'tests/test_network_core_layer_provider_postgres.py::test_real_core_layer_transport_preserves_two_custodied_generations[modern]',
            'tests/test_registry_generic_source_successor_postgres.py::test_generic_source_successor_core_layer_transport',
        ]
        named = [
            'tests/test_registry_generic_source_successor_postgres.py::test_generic_source_successor_refresh_replay',
            'tests/test_verified_witness_readiness_refusal_postgres.py::test_cheap_readiness_defers_mapper_refusal_and_recovers_exact_rejected_request',
            'tests/test_verified_witness_custom_publication_postgres.py::test_source_v2_manual_commands_preserve_custody_and_replay',
        ]
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary)
            support = source / 'tests/generic_source_successor_postgres_support.py'
            support.parent.mkdir()
            for contents, expected in ((None, baseline), ('async def legacy_fixture():\n    pass\n', baseline),
                                       ('async def _named_generic_source(monkeypatch):\n    pass\n', baseline + named)):
                with self.subTest(contents=contents):
                    if contents is not None:
                        support.write_text(contents)
                    result = bash_script(
                        input=CHECK_FUNCTIONS + '\nregistry_serving_external_native_nodeids',
                        env={**os.environ, 'SOURCE_ROOT': str(source), 'CI_ROOT': str(ROOT)},
                        capture_output=True, text=True, check=True,
                    )
                    self.assertEqual(result.stdout.splitlines(), expected)

    def test_publication_worker_additional_native_modules_are_closed_and_optional(self):
        modules = (
            "tests/test_registry_publication_address_preparation_postgres.py",
            "tests/test_registry_publication_heartbeat_postgres.py",
            "tests/test_registry_execution_catalog_postgres.py",
        )
        cases = [((), "", ""), (modules, "", "")]
        cases += [((path,), "", "") for path in modules]
        cases += [(modules, path, stage) for path in modules
                  for stage in ("dirty", "staged", "untracked", "symlink", "dangling")]
        cases += [((path,), path, stage) for path in modules for stage in ("deleted", "staged-deleted")]
        for selected, changed, stage in cases:
            with self.subTest(selected=selected, changed=changed, stage=stage), tempfile.TemporaryDirectory() as temporary:
                source = Path(temporary)
                self._initial_inventory_source(source, "historical", "", "")
                for name in selected:
                    path = source / name
                    path.touch()
                    if name == changed and stage in {"deleted", "staged-deleted"}:
                        path.unlink()
                    if name == changed and stage in {"symlink", "dangling"}:
                        path.unlink()
                        path.symlink_to(source / ("process/__init__.py" if stage == "symlink" else "missing"))
                result = bash_script(input=CHECK_FUNCTIONS + r'''
git() {
  if [[ "$3" = ls-tree && "${!#}" = "$CHANGED_PATH" ]] &&
      [[ "$FAIL_STAGE" = deleted || "$FAIL_STAGE" = staged-deleted ]]; then
    printf '%s\n' "$CHANGED_PATH"; return 0
  fi
  if [[ "${!#}" = "$CHANGED_PATH" ]] &&
      [[ "$FAIL_STAGE" = dirty || "$FAIL_STAGE" = staged || "$FAIL_STAGE" = untracked ]]; then return 1; fi
  return 0
}
publication_worker_native_test_paths
''', cwd=source, text=True, capture_output=True, timeout=10,
                    env={**os.environ, "SOURCE_ROOT": str(source), "CI_ROOT": str(ROOT),
                         "CHANGED_PATH": changed, "FAIL_STAGE": stage})
                self.assertEqual(result.returncode, int(bool(changed)), result.stderr)
                self.assertEqual(result.stdout.splitlines(), [] if changed else [*PUBLICATION_WORKER_HOST_TESTS, *selected])

    def test_initial_inventory_extends_only_a_complete_publication_worker(self):
        cases = [("historical", "", ""), ("current", "", ""), ("comments", "", ""),
                 ("operation-only", "", ""), ("import-only", "", "")]
        cases += [(layout, path, "") for layout in ("only", "partial") for path in INITIAL_INVENTORY_SOURCES]
        cases += [("current", path, "missing")
                  for path in (*INITIAL_INVENTORY_SOURCES, *INITIAL_INVENTORY_DEPENDENCIES)]
        cases += [("current", path, stage) for path in INITIAL_INVENTORY_SOURCES
                  for stage in ("dirty", "staged", "untracked", "symlink", "dangling", "syntax")]
        cases += [("current", path, "marker:" + marker) for path, marker in (
            ("process/registry_publication_queue.py", "validated_registry_initial_inventory_command"),
            ("process/registry_publication_queue.py", "enqueue_registry_initial_inventory"),
            ("process/registry_publication_execution.py", "complete_queued_registry_initial_inventory"),
            ("process/registry_publication_consumer.py", "complete_queued_registry_initial_inventory"),
            ("process/registry_publication_authority.py", "_PATHS"),
            ("process/registry_publication_authority.py", "_COMMAND_VALIDATORS"),
            ("api/endpoint/registry_publication.py", "queue_initial_inventory"),
        )]
        for layout, changed, stage in cases:
            with self.subTest(layout=layout, changed=changed, stage=stage), tempfile.TemporaryDirectory() as temporary:
                source = Path(temporary)
                self._initial_inventory_source(source, layout, changed, stage)
                result = bash_script(input=CHECK_FUNCTIONS + r'''
git() {
  if [[ "${!#}" = "$CHANGED_PATH" ]] &&
      [[ "$FAIL_STAGE" = dirty || "$FAIL_STAGE" = staged || "$FAIL_STAGE" = untracked ]]; then return 1; fi
  return 0
}
publication_worker_native_test_paths
''', cwd=source, text=True, capture_output=True, timeout=10,
                    env={**os.environ, "SOURCE_ROOT": str(source), "CI_ROOT": str(ROOT),
                         "CHANGED_PATH": changed, "FAIL_STAGE": stage})
                accepted = layout in {"historical", "comments", "current"} and not changed
                self.assertEqual(result.returncode, 0 if accepted else 1, result.stderr)
                expected = [*PUBLICATION_WORKER_HOST_TESTS]
                if layout == "current":
                    expected.append(INITIAL_INVENTORY_NATIVE_TEST)
                self.assertEqual(result.stdout.splitlines(), expected if accepted else [])

    def _initial_inventory_source(self, source, layout, changed, stage):
        if layout != "only":
            for name in (*PUBLICATION_WORKER_CAPABILITY, *PUBLICATION_WORKER_DEPENDENCIES):
                path = source / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
        if layout == "current":
            for name in INITIAL_INVENTORY_DEPENDENCIES:
                path = source / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
        selected = INITIAL_INVENTORY_SOURCES if layout == "current" else (
            {changed: INITIAL_INVENTORY_SOURCES[changed]} if layout in {"only", "partial"} else {})
        for name, content in selected.items():
            path = source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
        queue = source / "process/registry_publication_queue.py"
        if layout == "comments":
            queue.write_text("# publish_initial_inventory enqueue_registry_initial_inventory\n")
        elif layout == "operation-only":
            queue.write_text("OPERATIONS = ('publish_initial_inventory',)\n")
        elif layout == "import-only":
            queue.write_text("from synthetic import validated_registry_initial_inventory_command\n")
        path = source / changed
        if stage == "missing":
            path.unlink()
        elif stage in {"symlink", "dangling"}:
            path.unlink()
            path.symlink_to(source / ("process/__init__.py" if stage == "symlink" else "absent"))
        elif stage == "syntax":
            path.write_text("invalid Python !\n")
        elif stage.startswith("marker:"):
            path.write_text(path.read_text().replace(stage.partition(":")[2], "absent_marker"))

    def test_registry_dispatch_accepts_exactly_forty_eight_native_workers(self):
        script = CHECK_FUNCTIONS + "\n" + (
            "prepare_debug_rust_binaries() { printf 'admitted\\n'; exit 73; }\n"
            'run_postgres "$TEST_SHARD"\n'
        )
        accepted = tuple(f"registry-{index}" for index in range(48))
        rejected = ("registry-48", "registry-49", "registry-100", "registry-01", "registry--1", "registry-1x")
        for shard in (*accepted, *rejected):
            with self.subTest(shard=shard):
                result = bash_script(input=script, text=True, capture_output=True,
                                        env={**os.environ, "CI_DEPS_READY": "1", "TEST_SHARD": shard,
                                             "CI_ROOT": str(ROOT), "SOURCE_ROOT": str(ROOT)}, timeout=10)
                self.assertEqual(result.returncode, 73 if shard in accepted else 2, result.stderr)
                self.assertEqual("admitted" in result.stdout, shard in accepted)

    def test_registry_native_family_requires_complete_source_and_real_bindings(self):
        paths = tuple("tests/" + name + "_postgres.py" for name in (
            "test_network_registry", "test_network_serving_schema", "test_registry_record_store",
            "test_registry_targets", "test_registry_management_routes", "test_network_legacy_alias_adoption",
            "test_network_address_projection", "test_network_membership_copy",
            "test_network_membership_candidate_lifecycle", "test_network_membership_validation",
            "test_network_membership_candidate_indexes", "test_network_membership_serving_indexes",
            "test_network_membership_publication", "test_registry_source_observation_store",
            "test_registry_identity_materialization", "test_registry_source_admission", "test_registry_approval_store",
            "test_registry_approved_company_read",
            "test_registry_approval_preview", "test_network_membership_writer_closure", "test_network_serving_read",
            "test_network_address_read_scope", "test_registry_source_import",
            "test_network_membership_pipeline", "test_network_serving_routes",
            "test_registry_company_links",
            "test_manual_provider_identity_store", "test_manual_location_identity_store",
            "test_network_fhir_membership_source",
            "test_network_legacy_membership_source",
            "test_registry_management_permissions", "test_network_membership_draft_store",
            "test_registry_membership_approval",
            "test_network_approved_membership_source", "test_network_custom_address_source",
            "test_registry_publication_queue", "test_registry_publication_execution",
            "test_registry_publication_http",
            "test_registry_candidate_composition", "test_registry_issuer_resolution", "test_registry_issuer_http",
            "test_registry_retained_site_adoption", "test_registry_site_binding_store",
            "test_registry_site_membership_composition", "test_registry_source_site_catalog",
            "test_registry_source_site_http",
            "test_registry_planfinder_admission",
            "test_company_network_link_store",
            "test_network_source_binding_schema", "test_network_source_binding_store",
            "test_registry_network_binding_approval", "test_registry_source_binding_http",
            "test_network_approved_source_bindings",
            "test_provider_directory_insurance_network_batch", "test_provider_directory_cms_network_batch",
        ))
        paths = paths[:4] + REGISTRY_REQUIRED_TARGET_TESTS + paths[4:]
        paths += (
            "tests/test_registry_source_fetch.py",
            "tests/test_network_manual_provider_read_postgres.py", "tests/test_network_provider_routes_postgres.py",
            "tests/test_registry_network_catalog_read_postgres.py",
            "tests/test_registry_source_recipe_store_postgres.py", "tests/test_registry_source_recipe_composition_postgres.py",
            "tests/test_registry_manual_undo_postgres.py",
            "tests/test_registry_source_selection_receipt_postgres.py",
            "tests/test_network_initial_source_office_bindings_postgres.py",
            "tests/test_provider_directory_cms_resource_batch_postgres.py",
        )
        paths += REGISTRY_SOURCE_CUSTODY_TESTS
        self.assertEqual(len(paths), len(set(paths)))
        exports = (
            "encode_network_membership_batch", "encode_cms_mlr_observations", "encode_cms_planfinder_observations",
            "validate_network_catalog_batch", "validate_company_network_assertions",
            "encode_network_source_binding_batch", "build_registry_network_coverage", "parse_registry_target_ledger",
            "encode_registry_target_ledger_artifact", "encode_registry_required_target_review_artifact",
            "validate_registry_required_target_review_artifacts", "validate_registry_required_target_ledger_artifact",
            "extract_fhir_network_identity_batch", "encode_fhir_network_identity_batch",
            "canonicalize_batch", "canon_version",
        )
        workflow = yaml.safe_load((ROOT / ".github/workflows/healthcare.yml").read_text())
        setup = next(step for step in workflow["jobs"]["address-canonical-db-tests"]["steps"]
                     if step["name"] == "Prepare source and toolchain")
        self.assertEqual(setup["with"], {"postgres-schema-cache": "true"})
        cases = [(lane, "", "") for lane in (
            "core-services", "core-services-2", "core", "core-imports", "core-imports-2", "core-snapshots", "core-snapshots-2", "core-ptg", "directory-source", "directory-source-2", "directory-storage",
            "directory-address", "profile-storage", "profile-publication",
            *(f"registry-{index}" for index in range(48)),
        )]
        cases += [("core", path, "") for path in paths]
        cases += [("core", "only:" + path, "") for path in paths]
        cases += [("core", "", "missing-report:" + path) for path in paths]
        cases += [("core", absent, "") for absent in ("all", "all-with-model")]
        cases += [("core", "", stage) for stage in (
            "build", "install", "pytest", "drop", "rust-version", "asyncpg", *exports,
            "skipped", "error", "failure", "summary-skipped", "no-tests", "bad-count", "empty-report",
            "invalid-report", "large-report", "report-cleanup", "stale-registry-roster", "no-classname", "more-management-cases",
        )]
        cases += [("core", "", name + ":not-callable") for name in (
            "encode_registry_target_ledger_artifact", "encode_registry_required_target_review_artifact",
            "validate_registry_required_target_review_artifacts", "validate_registry_required_target_ledger_artifact",
        )]
        cases += [("registry-0", missing, "") for missing in ("all", "all-with-model", paths[-1])]
        cases += [("registry-0", "", stage) for stage in (
            "collection", "nodeids-cleanup", "wrong-selection", "duplicate-selection", "empty-selection",
        )]
        cases += [("registry-0", "", "prebuilt"), ("core", "", "prebuilt")]
        prebuilt_wheel = "ptg2_address_canon-0.0.0-cp314-cp314-linux_x86_64.whl"
        successful_shard_members = []
        for offset in range(0, len(cases), 4):
            with ExitStack() as temporaries:
                prepared, pending = [], []
                for lane, missing, failure in cases[offset:offset + 4]:
                    root = Path(temporaries.enter_context(tempfile.TemporaryDirectory()))
                    source, runner = root / "source", root / "runner"
                    (source / "support/ptg2_scanner").mkdir(parents=True)
                    (source / "tests").mkdir()
                    runner.mkdir()
                    only_member = missing.removeprefix("only:") if missing.startswith("only:") else ""
                    for path in paths:
                        if (path == only_member if only_member else path != missing and missing not in ("all", "all-with-model")):
                            (source / path).touch()
                    if missing == "all-with-model":
                        (source / "db/models").mkdir(parents=True)
                        (source / "db/models/network_registry.py").touch()
                    (source / "asyncpg.py").write_text(
                        "raise ImportError('synthetic dependency missing')\n" if failure == "asyncpg" else "", encoding="utf-8",
                    )
                    (source / "ptg2_address_canon.py").write_text(
                        "\n".join(
                            f"{name} = 0" if failure == name + ":not-callable" else f"def {name}(): pass"
                            for name in exports if name != failure
                        ), encoding="utf-8",
                    )
                    log = root / "calls"
                    prebuilt = root / "prebuilt"
                    if failure == "prebuilt":
                        prebuilt.mkdir()
                        (prebuilt / prebuilt_wheel).write_bytes(b"synthetic prebuilt wheel\n")
                        (prebuilt / "ptg2-address-canon-wheel.sha256").write_text(
                            f"{hashlib.sha256(b'synthetic prebuilt wheel\n').hexdigest()}  {prebuilt_wheel}\n")
                    script = CHECK_FUNCTIONS + r'''
prepare_debug_rust_binaries() { :; }
wait_for_service() { :; }
prepare_postgres() { :; }
run_core_postgres() { :; }
run_provider_directory_postgres() { :; }
run_provider_profile_postgres() { :; }
create_test_database() { printf 'create\t%s\n' "$1" >> "$CALL_LOG"; }
drop_test_database() {
  printf 'drop\t%s\n' "$1" >> "$CALL_LOG"
  [ "$FAIL_STAGE" != drop ]
}
psql() { printf 'extensions\t%s\n' "$*" >> "$CALL_LOG"; }
rustc() {
  [ "$FAIL_STAGE" != prebuilt ] || return 127
  echo "rustc $([ "$FAIL_STAGE" = rust-version ] && echo 1.100.0 || echo 1.101.0)"
}
rm() {
  if [[ "$FAIL_STAGE" = report-cleanup && "${!#}" = *"/healthcare-network-registry."* ]]; then return 23; fi
  if [[ "$FAIL_STAGE" = nodeids-cleanup && "${!#}" = *"/healthcare-registry-nodeids."* ]]; then return 23; fi
  command rm "$@"
}
python() {
  case "$*" in
    '-m maturin build '*)
      printf 'build\t%s\n' "$*" >> "$CALL_LOG"
      [ "$FAIL_STAGE" != build ] || return 17
      touch "${!#}/synthetic.whl" ;;
    '-c '*)
      printf 'exports\n' >> "$CALL_LOG"
      command python3 "$@" ;;
    'scripts/ci/shard_pytest_nodeids.py '*)
      printf 'collection\t%s\n' "$*" >> "$CALL_LOG"
      [ -z "${PYTEST_ADDOPTS-}" ] || { echo 'collection would be traced by coverage' >&2; return 97; }
      [ "$FAIL_STAGE" != collection ] || return 17
      command python3 - "$@" <<'PY'
import pathlib
import sys
arguments = sys.argv[1:]
count = int(arguments[arguments.index("--shard-count") + 1])
index = int(arguments[arguments.index("--shard-index") + 1])
modules = arguments[arguments.index("--") + 1:]
path = pathlib.Path(arguments[arguments.index("--output") + 1])
nodeids = [module + "::synthetic_native_test" for module in modules[index::count]]
import os
if os.environ["FAIL_STAGE"] == "duplicate-selection":
    nodeids += nodeids[:1]
if os.environ["FAIL_STAGE"] == "empty-selection":
    nodeids = []
path.write_text("\n".join(nodeids) + ("\n" if nodeids else ""))
with open(os.environ["CALL_LOG"], "a") as log:
    log.write("selection\t" + "\t".join(nodeids) + "\n")
PY
      ;;
    '-m pytest -q '*)
      test "$HLTHPRT_DB_DATABASE:$HLTHPRT_DB_DATABASE_OVERRIDE:$PGDATABASE" = "$PGDATABASE:$PGDATABASE:$PGDATABASE"
      printf 'pytest\t%s\t%s\t%s\n' "$NETWORK_REGISTRY_TEST_DSN" \
        "$HLTHPRT_NETWORK_MEMBERSHIP_POSTGRES_DSN" "$*" >> "$CALL_LOG"
      [ "$FAIL_STAGE" != pytest ] || return 17
      command python3 - "${!#}" "${@:4}" <<'PY'
import os
import pathlib
import sys
import xml.etree.ElementTree as ET
path = pathlib.Path(sys.argv[1])
stage = os.environ["FAIL_STAGE"]
if stage in ("empty-report", "invalid-report", "large-report"):
    path.write_text({"empty-report": "", "invalid-report": "<invalid", "large-report": "x" * (16 * 1024 * 1024 + 1)}[stage])
else:
    modules = [value for value in sys.argv[2:] if value.startswith("tests/") and value.endswith(".py")]
    selections = [value[1:] for value in sys.argv[2:] if value.startswith("@")]
    if selections:
        modules = [nodeid.split("::")[0] for nodeid in pathlib.Path(selections[0]).read_text().splitlines()]
    if stage == "wrong-selection":
        modules[0] = "tests/test_unselected.py"
    if stage.startswith("missing-report:"):
        modules.remove(stage.removeprefix("missing-report:"))
    if stage == "stale-registry-roster":
        modules = modules[:-1]
    if stage == "no-tests":
        modules = []
    if stage == "more-management-cases":
        modules.extend(["tests/test_registry_management_routes_postgres.py"] * 2)
    report = ET.Element("testsuites")
    suite = ET.SubElement(report, "testsuite", tests=str(len(modules) + (stage == "bad-count")),
                          skipped="1" if stage == "summary-skipped" else "0", errors="0", failures="0")
    for index, module in enumerate(modules):
        case = ET.SubElement(suite, "testcase", name="synthetic_native_test",
                             classname="" if stage == "no-classname" else module.removesuffix(".py").replace("/", "."))
        if stage == "more-management-cases" and index >= len(modules) - 2:
            case.set("classname", case.get("classname") + ".ExampleCases")
            case.set("name", f"synthetic_management_test_{index}")
        if index == 0 and stage in ("skipped", "error", "failure"):
            ET.SubElement(case, stage)
    ET.ElementTree(report).write(path, encoding="utf-8")
PY
      ;;
    '- '*) command python3 "$@" ;;
  esac
}
uv() {
  printf 'uv\t%s\n' "$*" >> "$CALL_LOG"
  [ "$FAIL_STAGE" != install ] || return 17
}
timeout() { shift 2; "$@"; }
run_postgres "$ROUTE_LANE"
test -z "${NETWORK_REGISTRY_TEST_DSN:-}${HLTHPRT_NETWORK_MEMBERSHIP_POSTGRES_DSN:-}"
'''
                    environment = {
                        **os.environ, "SOURCE_ROOT": str(source), "CI_ROOT": str(ROOT), "RUNNER_TEMP": str(runner),
                        "CI_DEPS_READY": "1", "COVERAGE_BASE_SHA": "a" * 40, "CALL_LOG": str(log),
                        "ROUTE_LANE": lane, "FAIL_STAGE": failure,
                        "NETWORK_REGISTRY_TEST_DSN": "", "HLTHPRT_NETWORK_MEMBERSHIP_POSTGRES_DSN": "",
                    }
                    environment.pop("CI_RUST_BINARIES", None)
                    if failure == "prebuilt":
                        environment["CI_RUST_BINARIES"] = str(prebuilt)
                    prepared.append((lane, missing, failure, only_member))
                    pending.append((root, source, runner, log, script, environment, ""))
                results = self._run_optional_native_cases(pending, timeout=None, cwd=ROOT)
                for (lane, missing, failure, only_member), (root, source, runner, log, result) in zip(
                        prepared, results, strict=True):
                    with self.subTest(lane=lane, missing=missing, failure=failure):
                        if isinstance(result, (OSError, subprocess.SubprocessError)):
                            raise result
                        selected = (lane == "core" or lane.startswith("registry-")) and (missing != "all" or lane.startswith("registry-"))
                        expected = 17 if failure in ("build", "install", "pytest", "collection") else 1 if failure not in ("", "more-management-cases", "prebuilt") or (selected and missing) else 0
                        self.assertEqual(result.returncode, expected, result.stderr)
                        calls = log.read_text().splitlines() if log.exists() else []
                        if failure in ("report-cleanup", "nodeids-cleanup"):
                            report_paths = list(runner.iterdir())
                            self.assertEqual(len(report_paths), 1)
                            self.assertTrue(report_paths[0].name.startswith("healthcare-"))
                            report_paths[0].unlink()
                        self.assertEqual(list(runner.iterdir()), [])
                        if not selected or missing or failure == "rust-version":
                            if lane in ("core-services", "directory-source", "directory-source-2", "directory-address", "profile-publication"):
                                self.assertEqual(len(calls), 3)
                                self.assertTrue(calls[0].startswith("build\t-m maturin build "))
                                self.assertTrue(calls[1].startswith("uv\t--no-config pip install "))
                                self.assertTrue(calls[2].startswith("uv\t--no-config pip check "))
                            else:
                                self.assertEqual(calls, [])
                            if selected and missing:
                                if missing == "all":
                                    self.assertIn("Native registry shard requires registry source and tests", result.stderr)
                                else:
                                    required = (next(path for path in paths if path != only_member) if only_member
                                                else paths[0] if missing == "all-with-model" else missing)
                                    self.assertIn(f"Missing required native registry test: {required}", result.stderr)
                            continue
                        if failure == "prebuilt":
                            self.assertFalse(any(call.startswith("build\t") for call in calls))
                            self.assertTrue(calls[0].endswith(f"/prebuilt/{prebuilt_wheel}"))
                            self.assertRegex(result.stdout, r"CI_PHASE end name=rust-wheel-reuse elapsed_seconds=\d+ exit_code=0")
                            install_calls = calls
                        else:
                            self.assertTrue(calls[0].startswith("build\t-m maturin build --locked --features python-extension --out "))
                            self.assertNotIn("--release", calls[0])
                            install_calls = calls[1:]
                        runs = [call for call in calls if call.startswith("pytest\t")]
                        report_failures = {"skipped", "error", "failure", "summary-skipped", "no-tests", "bad-count",
                                           "empty-report", "invalid-report", "large-report", "report-cleanup",
                                           "stale-registry-roster", "no-classname", "wrong-selection", "duplicate-selection", "empty-selection", "nodeids-cleanup"}
                        self.assertEqual(len(runs), int(failure in ("", "pytest", "drop", "more-management-cases", "prebuilt") or failure in report_failures
                                                        or failure.startswith("missing-report:")))
                        if runs:
                            self.assertRegex(result.stdout, rf"CI_PHASE end name=network-registry-postgres-tests elapsed_seconds=\d+ exit_code={expected}")
                            self.assertTrue(install_calls[0].startswith("uv\t--no-config pip install --python "))
                            self.assertIn(" --no-build --no-deps ", install_calls[0])
                            self.assertTrue(install_calls[1].startswith("uv\t--no-config pip check --python "))
                            _, registry_dsn, membership_dsn, arguments = runs[0].split("\t", 3)
                            self.assertEqual(registry_dsn, membership_dsn)
                            self.assertRegex(registry_dsn, r"@127\.0\.0\.1:5440/hc_network_registry_[0-9a-f]{32}$")
                            selected_arguments = shlex.split(arguments)
                            if lane.startswith("registry-"):
                                collection = next(call for call in calls if call.startswith("collection\t"))
                                collected = shlex.split(collection.split("\t", 1)[1])
                                self.assertEqual(collected[:5], ["scripts/ci/shard_pytest_nodeids.py", "--shard-count", "48",
                                                                "--shard-index", lane.removeprefix("registry-")])
                                self.assertEqual(collected[collected.index("--") + 1:], list(paths))
                                if not failure:
                                    selection = next(call for call in calls if call.startswith("selection\t"))
                                    successful_shard_members.extend(
                                        nodeid.split("::", 1)[0] for nodeid in selection.split("\t")[1:]
                                    )
                                self.assertEqual(selected_arguments[:3], ["-m", "pytest", "-q"])
                                self.assertEqual(len(selected_arguments), 7)
                                selection_path = Path(selected_arguments[3].removeprefix("@"))
                                self.assertEqual(selection_path.parent, runner)
                                self.assertFalse(selection_path.exists())
                            else:
                                self.assertEqual(selected_arguments[:-3], ["-m", "pytest", "-q", *paths])
                            self.assertEqual(selected_arguments[-3], "--verbosity=1")
                            self.assertEqual(selected_arguments[-2], "--junitxml")
                            self.assertEqual(Path(selected_arguments[-1]).parent, runner)
                            self.assertFalse(Path(selected_arguments[-1]).exists())
                            database = registry_dsn.rsplit("/", 1)[1]
                            self.assertEqual(calls[-1], f"drop\t{database}")
                            self.assertEqual(calls.count(f"create\t{database}"), 1)
                            self.assertLess(calls.index("exports"), calls.index(f"create\t{database}"))
                            extensions = next(call for call in calls if call.startswith("extensions\t"))
                            for name in ("intarray", "btree_gin", "postgis"):
                                self.assertIn(f"CREATE EXTENSION IF NOT EXISTS {name} WITH SCHEMA public", extensions)

        self.assertEqual(len(successful_shard_members), len(set(successful_shard_members)))
        self.assertCountEqual(successful_shard_members, paths)

    def test_provider_native_capabilities_match_the_actual_closed_rosters(self):
        for helper, capability, dependencies, native_tests in (
            ("provider_plan", PROVIDER_PLAN_CAPABILITY, PROVIDER_PLAN_DEPENDENCIES, PROVIDER_PLAN_HOST_TESTS),
            ("cms_profile", CMS_PROFILE_CAPABILITY, CMS_PROFILE_DEPENDENCIES, CMS_PROFILE_HOST_TESTS),
            ("cms_profile_directory", CMS_PROFILE_DIRECTORY_CAPABILITY, CMS_PROFILE_DIRECTORY_DEPENDENCIES, CMS_PROFILE_DIRECTORY_HOST_TESTS),
            ("managed_provider_detail", MANAGED_DETAIL_CAPABILITY, MANAGED_DETAIL_DEPENDENCIES, MANAGED_DETAIL_HOST_TESTS),
            ("managed_provider_collection", MANAGED_COLLECTION_CAPABILITY, MANAGED_COLLECTION_DEPENDENCIES, MANAGED_COLLECTION_HOST_TESTS),
            ("managed_pricing_source", MANAGED_PRICING_SOURCE_CAPABILITY, MANAGED_PRICING_SOURCE_DEPENDENCIES, MANAGED_PRICING_SOURCE_HOST_TESTS),
        ):
            body = CHECK_FUNCTIONS.split(helper + "_native_test_paths() {\n", 1)[1].split("\n}\n", 1)[0]
            declared = shlex.split(body.split("  local capability=(\n", 1)[1].split("\n  )", 1)[0])
            self.assertEqual(tuple(declared), capability)
            required = body.split('require_native_source_files "${capability[@]}"', 1)[1].split(" || return 1", 1)[0]
            self.assertEqual(tuple(shlex.split(required.replace("\\\n", ""))), dependencies)
            emitted = body.split("printf '%s\\n' ", 1)[1]
            self.assertEqual(tuple(shlex.split(emitted.replace("\\\n", ""))), native_tests)

    def test_provider_optional_native_groups_are_independent_and_coexist(self):
        dependencies = (*PROVIDER_PLAN_DEPENDENCIES, *CMS_PROFILE_DEPENDENCIES,
                        *(path for path in CMS_PROFILE_DIRECTORY_DEPENDENCIES if path not in CMS_PROFILE_CAPABILITY))
        previous = (*PROVIDER_PLAN_CAPABILITY, *CMS_PROFILE_CAPABILITY, *dependencies)
        complete = (*previous, *CMS_PROFILE_DIRECTORY_CAPABILITY)
        managed = (*complete, *MANAGED_DETAIL_CAPABILITY, *MANAGED_DETAIL_REQUIRED)
        collection = (*complete, *MANAGED_COLLECTION_CAPABILITY, *MANAGED_COLLECTION_REQUIRED)
        combined = (*managed, *MANAGED_COLLECTION_CAPABILITY, *MANAGED_COLLECTION_REQUIRED)
        for present in (dependencies, previous, complete, managed, collection, combined):
            with self.subTest(present=present), tempfile.TemporaryDirectory() as temporary:
                source = Path(temporary)
                for name in present:
                    path = source / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.touch()
                script = CHECK_FUNCTIONS + "\ngit() { return 0; }\nprovider_plan_native_test_paths && cms_profile_native_test_paths && cms_profile_directory_native_test_paths && managed_provider_detail_native_test_paths && managed_provider_collection_native_test_paths\n"
                result = bash_script(input=script, cwd=source,
                    env={**os.environ, "SOURCE_ROOT": str(source), "CI_ROOT": str(ROOT)},
                    capture_output=True, text=True, timeout=10, check=False)
                self.assertEqual(result.returncode, 0, result.stderr)
                actual = result.stdout.splitlines()
                expected = ([*PROVIDER_PLAN_HOST_TESTS, *CMS_PROFILE_HOST_TESTS, *CMS_PROFILE_DIRECTORY_HOST_TESTS]
                            if present in (complete, managed, collection, combined) else
                            [*PROVIDER_PLAN_HOST_TESTS, *CMS_PROFILE_HOST_TESTS] if present == previous else [])
                if present in (managed, combined):
                    expected.extend(MANAGED_DETAIL_HOST_TESTS)
                if present in (collection, combined):
                    expected.extend(MANAGED_COLLECTION_HOST_TESTS)
                self.assertEqual(actual, expected)
                self.assertEqual(len(actual), len(set(actual)))

    def test_managed_pricing_source_requires_clean_tracked_files_and_present_parents(self):
        required = tuple(dict.fromkeys((*MANAGED_PRICING_SOURCE_CAPABILITY, *MANAGED_PRICING_SOURCE_REQUIRED)))
        cases = [("legacy", ""), ("complete", "")]
        cases += [(stage, path) for path in MANAGED_PRICING_SOURCE_CAPABILITY
                  for stage in ("dirty", "staged", "untracked", "symlink", "dangling")]
        cases += [("missing", CMS_PROFILE_DIRECTORY_CAPABILITY[0]),
                  ("missing", MANAGED_COLLECTION_CAPABILITY[0]),
                  ("missing", MANAGED_DETAIL_CAPABILITY[1])]
        for stage, changed in cases:
            with self.subTest(stage=stage, changed=changed), tempfile.TemporaryDirectory() as temporary:
                source = Path(temporary)
                selected = required if stage != "legacy" else tuple(
                    path for path in required if path not in MANAGED_PRICING_SOURCE_CAPABILITY)
                for name in selected:
                    path = source / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.touch()
                environment = {**os.environ, "SOURCE_ROOT": str(source), "CI_ROOT": str(ROOT),
                               "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
                for arguments in (["init", "-q"], ["add", "--", "."],
                                  ["-c", "user.name=Synthetic", "-c", "user.email=fixture@example.test",
                                   "commit", "-qm", "Fixture"]):
                    subprocess.run(["git", *arguments], cwd=source, env=environment,
                                   check=True, capture_output=True, text=True)
                if changed:
                    path = source / changed
                    if stage in {"symlink", "dangling", "missing"}:
                        path.unlink()
                    if stage in {"symlink", "dangling"}:
                        path.symlink_to(source / (MANAGED_PRICING_SOURCE_CAPABILITY[-1]
                                                 if stage == "symlink" else "absent"))
                    if stage in {"dirty", "staged"}:
                        path.write_text("synthetic change\n")
                    if stage == "staged":
                        subprocess.run(["git", "add", "--", changed], cwd=source, env=environment, check=True)
                    if stage == "untracked":
                        subprocess.run(["git", "rm", "--cached", "-q", "--", changed],
                                       cwd=source, env=environment, check=True)
                result = bash_script(input=CHECK_FUNCTIONS + "\nmanaged_pricing_source_native_test_paths\n",
                    cwd=source, env=environment, capture_output=True, text=True, timeout=10, check=False)
                self.assertEqual(result.returncode, int(bool(changed)), result.stderr)
                expected = list(MANAGED_PRICING_SOURCE_HOST_TESTS) if stage == "complete" else []
                self.assertEqual(result.stdout.splitlines(), expected)
                if changed:
                    expected_error = ("not clean tracked source" if stage in {"dirty", "staged", "untracked"}
                                      else "Missing or invalid native capability")
                    self.assertIn(expected_error, result.stderr)

    def test_collection_native_family_requires_present_profile_directory_capability(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary)
            for name in (*MANAGED_COLLECTION_CAPABILITY, *MANAGED_COLLECTION_DEPENDENCIES):
                if name in CMS_PROFILE_DIRECTORY_CAPABILITY:
                    continue
                path = source / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
            script = CHECK_FUNCTIONS + "\ngit() { return 0; }\nmanaged_provider_collection_native_test_paths\n"
            result = bash_script(input=script, cwd=source,
                env={**os.environ, "SOURCE_ROOT": str(source), "CI_ROOT": str(ROOT)},
                capture_output=True, text=True, timeout=10, check=False)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn("Missing or invalid native capability file", result.stderr)
            self.assertNotIn(MANAGED_COLLECTION_HOST_TESTS[0], result.stdout)

    def test_optional_company_pricing_and_maintenance_native_routes_fail_closed(self):
        self._check_optional_native_routes()

    def test_managed_pricing_source_native_routes_fail_closed(self):
        self._check_optional_native_routes(only_kinds={"managed-pricing-source"})

    def test_registry_source_lifecycle_uses_current_native_publication_support(self):
        support_paths = (
            "tests/cms_npd_admission_postgres_support.py",
            "tests/cms_registry_recipe_postgres_support.py",
            "tests/cms_registry_complete_publication_postgres_support.py",
            "tests/cms_registry_wal_support.py",
            "tests/registry_candidate_custody_postgres_support.py",
        )
        body = CHECK_FUNCTIONS.split("registry_source_lifecycle_native_test_paths() {\n", 1)[1].split("\n}\n", 1)[0]
        required = body.split('require_native_source_files "${capability[@]}"', 1)[1].split(" || return 1", 1)[0]
        self.assertTrue(set(support_paths).issubset(shlex.split(required.replace("\\\n", ""))))
        self.assertNotIn("cms_generic_source_native_support.py", body)
        paths = tuple(dict.fromkeys((*REGISTRY_SOURCE_LIFECYCLE_CAPABILITY, *REGISTRY_SOURCE_LIFECYCLE_DEPENDENCIES)))
        for missing in (None, *support_paths):
            with self.subTest(missing=missing), tempfile.TemporaryDirectory() as temporary:
                source = Path(temporary)
                for name in paths:
                    if name == missing:
                        continue
                    target = source / name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.touch()
                result = bash_script(input=CHECK_FUNCTIONS + "\ngit() { return 0; }\nregistry_source_lifecycle_native_test_paths\n",
                    cwd=source, env={**os.environ, "SOURCE_ROOT": str(source), "CI_ROOT": str(ROOT)},
                    capture_output=True, text=True, timeout=10, check=False)
                self.assertEqual(result.returncode, int(missing is not None), result.stderr)
                self.assertEqual(result.stdout.splitlines(), [] if missing else list(REGISTRY_SOURCE_LIFECYCLE_TESTS))
                if missing:
                    self.assertIn("Missing or invalid native capability file: " + missing, result.stderr)

    def test_registry_source_lifecycle_native_routes_fail_closed(self):
        self._check_optional_native_routes(only_kinds={"source-lifecycle"})

    def test_registry_migration_native_routes_fail_closed(self):
        self._check_optional_native_routes(only_kinds={"registry-preparation", "candidate-custody"})

    def _run_optional_native_cases(self, prepared, *, timeout=30, cwd=None):
        """Execute isolated route fixtures without moving assertions into workers."""
        def run(case):
            root, source, runner, log, script, environment, call = case
            try:
                result = bash_script(input=script + "\n" + call,
                    env=environment, cwd=source if cwd is None else cwd, capture_output=True, text=True,
                    timeout=timeout, check=False)
            except (OSError, subprocess.SubprocessError) as error:
                result = error
            return root, source, runner, log, result

        with ThreadPoolExecutor(max_workers=4) as pool:
            return list(pool.map(run, prepared))

    def _run_optional_native_shards(self, script, environment, source, timeout):
        """Share a closed source fixture across isolated positive shard routes."""
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        shared_source = root / "source"
        shutil.copytree(source, shared_source)
        shutil.copy2(timeout, root / "timeout")
        inventory = {str(path.relative_to(shared_source)): path.read_bytes()
                     for path in shared_source.rglob("*") if path.is_file()}

        prepared = []
        for shard in range(48):
            case_root = root / str(shard)
            runner, log = case_root / "runner", case_root / "calls"
            runner.mkdir(parents=True)
            case_environment = {
                **environment, "SOURCE_ROOT": str(shared_source), "RUNNER_TEMP": str(runner),
                "CALL_LOG": str(log), "SELECTION_LOG": str(case_root / "selections"),
                "PATH": str(root) + os.pathsep + os.environ["PATH"],
            }
            prepared.append((case_root, shared_source, runner, log, script, case_environment,
                             f"run_network_registry_postgres {shard}"))
        results = dict(zip(map(str, range(48)), self._run_optional_native_cases(prepared), strict=True))
        observed = {str(path.relative_to(shared_source)): path.read_bytes()
                    for path in shared_source.rglob("*") if path.is_file()}
        return results, inventory, observed

    def _check_optional_native_routes(self, only_kinds=None):
        dedicated_kinds = {"managed-pricing-source", "source-lifecycle", "registry-preparation", "candidate-custody"}
        registry_roster = tuple(shlex.split(CHECK_FUNCTIONS.split(
            "run_network_registry_postgres() (\n", 1)[1].split("  local registry_tests=(\n", 1)[1].split("\n  )", 1)[0]))
        shard_members_by_kind = {}
        manual_swap_shard_extensions = []
        for kind, capability, dependencies in (
            ("company", COMPANY_ASSERTION_CAPABILITY, COMPANY_ASSERTION_DEPENDENCIES),
            ("naic", NAIC_CAPABILITY, NAIC_DEPENDENCIES),
            ("publication-worker", PUBLICATION_WORKER_CAPABILITY, PUBLICATION_WORKER_DEPENDENCIES),
            ("benefit-plans", BENEFIT_PLAN_CAPABILITY, BENEFIT_PLAN_DEPENDENCIES),
            ("publication-ptg-runtime", PUBLICATION_PTG_RUNTIME_CAPABILITY, PUBLICATION_PTG_RUNTIME_DEPENDENCIES),
            ("manual-location-commands", MANUAL_LOCATION_COMMANDS_CAPABILITY, MANUAL_LOCATION_COMMANDS_DEPENDENCIES),
            ("company-groups", COMPANY_GROUP_CAPABILITY, COMPANY_GROUP_DEPENDENCIES),
            ("completion", REGISTRY_COMPLETION_CAPABILITY, REGISTRY_COMPLETION_DEPENDENCIES),
            ("pricing", REGISTRY_PRICING_CAPABILITY, REGISTRY_PRICING_DEPENDENCIES),
            ("manual-swaps", MANUAL_SOURCE_SWAP_CAPABILITY, MANUAL_SOURCE_SWAP_DEPENDENCIES),
            ("canonical-cutover", CANONICAL_CUTOVER_CAPABILITY, CANONICAL_CUTOVER_DEPENDENCIES),
            ("provider-plan", PROVIDER_PLAN_CAPABILITY, PROVIDER_PLAN_DEPENDENCIES),
            ("cms-profile", CMS_PROFILE_CAPABILITY, CMS_PROFILE_DEPENDENCIES),
            ("cms-profile-directory", CMS_PROFILE_DIRECTORY_CAPABILITY, CMS_PROFILE_DIRECTORY_DEPENDENCIES),
            ("managed-detail", MANAGED_DETAIL_CAPABILITY, MANAGED_DETAIL_REQUIRED),
            ("managed-collection", MANAGED_COLLECTION_CAPABILITY, MANAGED_COLLECTION_REQUIRED),
            ("managed-pricing-source", MANAGED_PRICING_SOURCE_CAPABILITY, MANAGED_PRICING_SOURCE_REQUIRED),
            ("source-lifecycle", REGISTRY_SOURCE_LIFECYCLE_CAPABILITY, REGISTRY_SOURCE_LIFECYCLE_DEPENDENCIES),
            ("registry-preparation", REGISTRY_PREPARATION_CAPABILITY, REGISTRY_PREPARATION_DEPENDENCIES),
            ("candidate-custody", REGISTRY_CUSTODY_CAPABILITY, REGISTRY_CUSTODY_DEPENDENCIES),
            ("maintenance", PROFILE_MAINTENANCE_CAPABILITY, PROFILE_MAINTENANCE_DEPENDENCIES),
        ):
            if (only_kinds is None and kind in dedicated_kinds) or (only_kinds is not None and kind not in only_kinds):
                continue
            shard_members = []
            shard_results = None
            cases = [("legacy", "", "", ""), ("complete", "", "", "")]
            required = dependencies if kind in {"pricing", "canonical-cutover"} else (*capability, *dependencies)
            if kind == "manual-location-commands":
                required = (*capability[:-1], *dependencies)
            cases += [("complete", path, "", "") for path in required]
            cases += [("only", path, "", "") for path in (capability[-1:] if kind == "manual-location-commands" else capability)]
            cases += [("complete", capability[0], stage, "") for stage in ("symlink", "dangling", "dirty", "untracked")]
            cases += [("complete", "", stage, "") for stage in (
                "skipped", "empty", "missing-family", "invalid-report", "pytest", "drop", "report-cleanup")]
            if kind in {"canonical-cutover", "publication-worker", "publication-ptg-runtime", "manual-location-commands", "benefit-plans", "registry-preparation", "candidate-custody"}:
                cases.append(("complete", "", "duplicate", ""))
            if kind in {"provider-plan", "cms-profile", "cms-profile-directory", "managed-detail", "managed-collection", "managed-pricing-source", "source-lifecycle"}:
                cases += [("complete", "", "missing-family:" + path, "") for path in
                          (REGISTRY_SOURCE_LIFECYCLE_TESTS if kind == "source-lifecycle" else capability)
                          if path.endswith("_postgres.py")]
            if kind in {"publication-worker", "publication-ptg-runtime"}:
                cases.append(("complete", "", "cancel", ""))
                cases.append(("complete", "", "worker-exports", ""))
                cases += [("complete", "", "missing-family:" + path, "") for path in
                          (PUBLICATION_WORKER_HOST_TESTS if kind == "publication-worker" else PUBLICATION_PTG_RUNTIME_HOST_TESTS)]
            if kind == "benefit-plans":
                cases += [("complete", "", "missing-family:" + path, "") for path in BENEFIT_PLAN_HOST_TESTS]
            if kind == "publication-ptg-runtime":
                cases.append(("complete", "", "runtime-exports", ""))
            if kind == "manual-location-commands":
                cases += [("complete", "", stage, "") for stage in ("manual-location-exports", "cancel")]

            if kind in {"company", "company-groups", "completion", "pricing", "manual-swaps", "canonical-cutover", "naic", "publication-worker", "publication-ptg-runtime", "manual-location-commands", "benefit-plans", "provider-plan", "cms-profile", "cms-profile-directory", "managed-detail", "managed-collection", "managed-pricing-source", "source-lifecycle", "registry-preparation", "candidate-custody"}:
                cases += [("complete", "", "", str(index)) for index in range(48)]
            else:
                cases += [("complete", "", "", "publication")]
            for offset in range(0, len(cases), 4):
                with ExitStack() as temporaries:
                    prepared, pending = [], []
                    for case in cases[offset:offset + 4]:
                        layout, changed, stage, shard = case
                        if shard.isdecimal() and shard_results is not None:
                            root, source, runner, log, result = shard_results[shard]
                        else:
                            root = Path(temporaries.enter_context(tempfile.TemporaryDirectory()))
                            source, runner, log = root / "source", root / "runner", root / "calls"
                            source.mkdir()
                            runner.mkdir()
                            for path in registry_roster if kind in {"company", "company-groups", "completion", "pricing", "manual-swaps", "canonical-cutover", "naic", "publication-worker", "publication-ptg-runtime", "manual-location-commands", "benefit-plans", "provider-plan", "cms-profile", "cms-profile-directory", "managed-detail", "managed-collection", "managed-pricing-source", "source-lifecycle", "registry-preparation", "candidate-custody"} else ():
                                target = source / path
                                target.parent.mkdir(parents=True, exist_ok=True)
                                target.touch()
                            if kind == "manual-swaps" and layout == "complete":
                                for path in (*COMPANY_ASSERTION_CAPABILITY, *COMPANY_ASSERTION_DEPENDENCIES):
                                    if path == changed and not stage:
                                        continue
                                    target = source / path
                                    target.parent.mkdir(parents=True, exist_ok=True)
                                    target.touch()
                            if kind in {"publication-ptg-runtime", "benefit-plans", "source-lifecycle"} and layout == "complete":
                                for path in (*PUBLICATION_WORKER_CAPABILITY, *PUBLICATION_WORKER_DEPENDENCIES):
                                    if path == changed and not stage:
                                        continue
                                    target = source / path
                                    target.parent.mkdir(parents=True, exist_ok=True)
                                    target.touch()
                            selected = (capability[:1] if kind == "manual-location-commands" else ()) if layout == "legacy" else (changed,) if layout == "only" else (*capability, *dependencies)
                            for path in selected:
                                if path == changed and not stage and layout != "only":
                                    continue
                                target = source / path
                                target.parent.mkdir(parents=True, exist_ok=True)
                                target.touch()
                            if kind in {"completion", "pricing", "canonical-cutover", "naic", "publication-worker", "publication-ptg-runtime", "manual-location-commands", "benefit-plans", "provider-plan", "cms-profile", "cms-profile-directory", "managed-detail", "managed-collection", "managed-pricing-source", "source-lifecycle", "registry-preparation", "candidate-custody"} and layout == "complete" and changed in registry_roster and not stage:
                                (source / changed).unlink()
                            if stage in ("symlink", "dangling"):
                                target = source / changed
                                target.unlink()
                                live = registry_roster[0] if kind in {"company", "company-groups", "completion", "pricing", "manual-swaps", "canonical-cutover", "naic", "publication-worker", "publication-ptg-runtime", "manual-location-commands", "benefit-plans", "provider-plan", "cms-profile", "cms-profile-directory", "managed-detail", "managed-collection", "managed-pricing-source", "source-lifecycle", "registry-preparation", "candidate-custody"} else dependencies[0]
                                target.symlink_to(source / (live if stage == "symlink" else "absent"))
                            timeout = root / "timeout"
                            timeout.write_text(f"#!{sys.executable}\n" + r'''
import json, os, pathlib, signal, sys, xml.etree.ElementTree as ET
arguments = sys.argv[1:]
# A dealt shard runs from a node-id file and states the longer budget.
budget = "600s" if arguments[6].startswith("@") else "420s"
assert arguments[:6] == ["--foreground", budget, "python", "-m", "pytest", "-q"]
record = {"event": "pytest", "arguments": arguments, "registry": os.getenv("NETWORK_REGISTRY_TEST_DSN"),
          "migration": os.getenv("HLTHPRT_PTG2_V4_MIGRATION_POSTGRES_DSN"), "map": os.getenv("HLTHPRT_PTG2_V4_MAP_POSTGRES_TEST"),
          "profile": os.getenv("HLTHPRT_PROVIDER_DIRECTORY_PROFILE_POSTGRES_DSN"),
          "cms_admission": os.getenv("HLTHPRT_CMS_NPD_ADMISSION_TEST_DSN"),
          "database": os.getenv("HLTHPRT_DB_DATABASE"), "override": os.getenv("HLTHPRT_DB_DATABASE_OVERRIDE"),
          "schema_alias": os.getenv("DB_SCHEMA")}
with open(os.environ["CALL_LOG"], "a") as log: log.write(json.dumps(record) + "\n")
if os.environ["FAIL_STAGE"] == "pytest": sys.exit(17)
if os.environ["FAIL_STAGE"] == "cancel": os.kill(os.getppid(), signal.SIGTERM); sys.exit(143)
if "--junitxml" not in arguments: sys.exit(0)
path = pathlib.Path(arguments[arguments.index("--junitxml") + 1])
if os.environ["FAIL_STAGE"] == "invalid-report": path.write_text("<invalid"); sys.exit(0)
selections = [a[1:] for a in arguments if a.startswith("@")]
modules = [n.split("::")[0] for n in pathlib.Path(selections[0]).read_text().splitlines()] if selections else [a for a in arguments if a.startswith("tests/") and a.endswith(".py")]
record["modules"] = modules
with open(os.environ["SELECTION_LOG"], "a") as log: log.write(json.dumps(modules) + "\n")
if os.environ["FAIL_STAGE"] == "empty": modules = []
if os.environ["FAIL_STAGE"] == "missing-family": modules = [m for m in modules if m != os.environ["NEW_NATIVE_TEST"]]
if os.environ["FAIL_STAGE"].startswith("missing-family:"): modules.remove(os.environ["FAIL_STAGE"].split(":", 1)[1])
report = ET.Element("testsuites"); suite = ET.SubElement(report, "testsuite", tests=str(len(modules)), skipped="0", errors="0", failures="0")
for module in modules:
    case = ET.SubElement(suite, "testcase", classname=module.removesuffix(".py").replace("/", "."), name="synthetic_native_test")
    if os.environ["FAIL_STAGE"] == "skipped": ET.SubElement(case, "skipped")
if os.environ["FAIL_STAGE"] == "duplicate":
    ET.SubElement(suite, "testcase", classname=modules[-1].removesuffix(".py").replace("/", "."), name="synthetic_native_test")
    suite.set("tests", str(len(modules) + 1))
path.write_bytes(ET.tostring(report))
''')
                            timeout.chmod(0o755)
                            environment = {
                                **os.environ, "SOURCE_ROOT": str(source), "CI_ROOT": str(ROOT), "RUNNER_TEMP": str(runner),
                                "CALL_LOG": str(log), "SELECTION_LOG": str(root / "selections"), "FAIL_STAGE": stage, "CHANGED_PATH": changed,
                                "NEW_NATIVE_TEST": capability[-1], "PATH": str(root) + os.pathsep + os.environ["PATH"],
                                "HLTHPRT_DB_USER": "postgres", "HLTHPRT_DB_PASSWORD": "synthetic",
                                "HLTHPRT_DB_HOST": "127.0.0.1", "HLTHPRT_DB_PORT": "5432",
                                "HLTHPRT_DB_DATABASE": "base_test", "HLTHPRT_DB_DATABASE_OVERRIDE": "wrong",
                                "DB_SCHEMA": "stale", "HLTHPRT_PTG2_V4_MAP_POSTGRES_TEST": "0",
                                "HLTHPRT_PTG2_V4_MIGRATION_POSTGRES_DSN": "unchanged",
                                "HLTHPRT_CMS_NPD_ADMISSION_TEST_DSN": "unchanged-cms",
                            }
                            script = CHECK_FUNCTIONS + r'''
git() { [[ "$FAIL_STAGE" != dirty && "$FAIL_STAGE" != untracked ]] || [[ "${!#}" != "$CHANGED_PATH" ]]; }
rustc() { echo 'rustc 1.101.0'; }
verify_registry_native_wheel() {
  [[ "$2" = naic || "$2" = 1 || "$2" = publication-worker || "$2" = manual-location-commands ]] || return 99
  printf 'native-exports:%s\n' "$2" >> "$CALL_LOG"
  [[ "$FAIL_STAGE" != runtime-exports || "$2" != 1 ]] || return 17
  [[ "$FAIL_STAGE" != worker-exports || "$2" != publication-worker ]] || return 17
  [[ "$FAIL_STAGE" != manual-location-exports || "$2" != manual-location-commands ]] || return 17
}
install_address_canon_wheel() { printf 'wheel\n' >> "$CALL_LOG"; }
create_test_database() { printf 'create:%s\n' "$1" >> "$CALL_LOG"; }
drop_test_database() { printf 'drop:%s\n' "$1" >> "$CALL_LOG"; [[ "$FAIL_STAGE" != drop ]]; }
psql() { printf 'extensions:%s\n' "$*" >> "$CALL_LOG"; }
rm() { [[ "$FAIL_STAGE" != report-cleanup ]] || return 23; command rm "$@"; }
python() {
  if [[ "$1" = -c ]]; then printf 'exports\n' >> "$CALL_LOG"; return; fi
  if [[ "$1" = scripts/ci/shard_pytest_nodeids.py ]]; then
    command python3 - "$@" <<'PYSHARD'
import pathlib, sys
args = sys.argv[1:]; modules = args[args.index("--") + 1:]
selected = modules[int(args[args.index("--shard-index")+1])::int(args[args.index("--shard-count")+1])]
pathlib.Path(args[args.index("--output")+1]).write_text("".join(m + "::synthetic_native_test\n" for m in selected))
PYSHARD
  else command python3 "$@"; fi
}
'''
                            call = (f"run_network_registry_postgres {shard}" if kind in {"company", "company-groups", "completion", "pricing", "manual-swaps", "canonical-cutover", "naic", "publication-worker", "publication-ptg-runtime", "manual-location-commands", "benefit-plans", "provider-plan", "cms-profile", "cms-profile-directory", "managed-detail", "managed-collection", "managed-pricing-source", "source-lifecycle", "registry-preparation", "candidate-custody"} else
                                    "run_provider_profile_postgres postgresql://synthetic/runtime_test profile-publication"
                                    if shard == "publication" else "run_profile_control_maintenance_postgres")
                            if changed:
                                call = "if " + call + "; then exit 9; else exit 1; fi"
                            if shard.isdecimal():
                                shard_results, inventory, observed = self._run_optional_native_shards(
                                    script, environment, source, timeout)
                                self.assertEqual(observed, inventory)
                                root, source, runner, log, result = shard_results[shard]
                            else:
                                pending.append((root, source, runner, log, script, environment, call))
                                result = None
                        prepared.append((case, root, source, runner, log, result))
                    completed = iter(self._run_optional_native_cases(pending))
                    for case, root, source, runner, log, result in prepared:
                        layout, changed, stage, shard = case
                        if result is None:
                            root, source, runner, log, result = next(completed)
                        with self.subTest(kind=kind, layout=layout, changed=changed, stage=stage, shard=shard):
                            if isinstance(result, (OSError, subprocess.SubprocessError)):
                                raise result
                            expected = 143 if stage == "cancel" else 17 if stage in {"pytest", "runtime-exports", "worker-exports", "manual-location-exports"} else 1 if changed or stage else 0
                            self.assertEqual(result.returncode, expected, result.stderr)
                            calls = log.read_text().splitlines() if log.exists() else []
                            runs = [json.loads(line) for line in calls if line.startswith("{")]
                            if kind in {"publication-worker", "publication-ptg-runtime", "manual-location-commands", "benefit-plans"} and layout == "complete" and not changed:
                                modes = (["manual-location-commands"] if kind == "manual-location-commands" else
                                         ["publication-worker"] + (["1"] if kind == "publication-ptg-runtime" else []))
                                if stage == "worker-exports":
                                    modes = modes[:1]
                                self.assertEqual([c for c in calls if c.startswith("native-exports:")],
                                                 ["native-exports:" + mode for mode in modes])
                                if stage in {"worker-exports", "runtime-exports", "manual-location-exports"}:
                                    self.assertFalse(any(c.startswith("create:") for c in calls))
                            if kind == "maintenance":
                                runs = [run for run in runs if capability[-1] in run["arguments"]]
                            if changed:
                                self.assertFalse(calls)
                            elif not stage:
                                self.assertEqual(len(runs), int(kind in {"company", "company-groups", "completion", "pricing", "manual-swaps", "canonical-cutover", "naic", "publication-worker", "publication-ptg-runtime", "manual-location-commands", "benefit-plans", "provider-plan", "cms-profile", "cms-profile-directory", "managed-detail", "managed-collection", "managed-pricing-source", "source-lifecycle", "registry-preparation", "candidate-custody"} or layout == "complete"))
                            for run in runs:
                                if kind in {"company", "company-groups", "completion", "pricing", "manual-swaps", "canonical-cutover", "naic", "publication-worker", "publication-ptg-runtime", "manual-location-commands", "benefit-plans", "provider-plan", "cms-profile", "cms-profile-directory", "managed-detail", "managed-collection", "managed-pricing-source", "source-lifecycle", "registry-preparation", "candidate-custody"}:
                                    self.assertRegex(run["registry"], r"@127\.0\.0\.1:5440/hc_network_registry_[0-9a-f]{32}$")
                                    self.assertEqual(run["cms_admission"], run["registry"]
                                                     if kind in {"cms-profile", "cms-profile-directory", "managed-detail", "managed-collection", "managed-pricing-source", "source-lifecycle"}
                                                     and layout == "complete" else "unchanged-cms")
                                    if layout == "complete" and kind in {"company", "company-groups", "manual-swaps", "publication-ptg-runtime", "benefit-plans", "source-lifecycle"}:
                                        self.assertEqual(run["map"], "1")
                                        self.assertEqual(run["migration"], run["registry"])
                                    else:
                                        self.assertEqual((run["map"], run["migration"]), ("0", "unchanged"))
                                else:
                                    self.assertRegex(run["database"], r"^hc_cms_admission_test_[0-9a-f]{32}$")
                                    self.assertTrue(run["profile"].endswith("/" + run["database"]))
                                    self.assertIsNone(run["override"])
                                    self.assertIsNone(run["schema_alias"])
                                if not shard:
                                    self.assertEqual(capability[-1] in run["arguments"], layout == "complete")
                            if kind in {"company", "company-groups", "completion", "pricing", "manual-swaps", "canonical-cutover", "naic", "publication-worker", "publication-ptg-runtime", "manual-location-commands", "benefit-plans", "provider-plan", "cms-profile", "cms-profile-directory", "managed-detail", "managed-collection", "managed-pricing-source", "source-lifecycle", "registry-preparation", "candidate-custody"} and shard and not stage:
                                shard_members.extend(json.loads((root / "selections").read_text()))
                            if kind == "manual-swaps" and not changed:
                                extensions = [c for c in calls if c.startswith("extensions:")]
                                selected_modules = (*registry_roster, COMPANY_ASSERTION_CAPABILITY[-1], capability[-1])
                                if shard:
                                    selected_modules = selected_modules[int(shard)::48]
                                extension_count = sum("CREATE EXTENSION IF NOT EXISTS pg_trgm WITH SCHEMA public" in c for c in extensions)
                                self.assertEqual(extension_count, int(layout == "complete" and capability[-1] in selected_modules))
                                if shard and not stage:
                                    manual_swap_shard_extensions.append(extension_count)
                            created = [c[7:] for c in calls if c.startswith("create:")]
                            dropped = [c[5:] for c in calls if c.startswith("drop:")]
                            self.assertEqual(created, dropped)
                            leftovers = list(runner.iterdir())
                            if stage == "report-cleanup":
                                self.assertTrue(leftovers)
                                for path in leftovers: path.unlink()
                            else:
                                self.assertFalse(leftovers)
            shard_members_by_kind[kind] = shard_members
        if only_kinds is None or "manual-swaps" in only_kinds:
            self.assertEqual(len(manual_swap_shard_extensions), 48)
            self.assertEqual(sum(manual_swap_shard_extensions), 1)
        for kind, extras in (("company", (COMPANY_ASSERTION_CAPABILITY[-1],)),
                             ("company-groups", (COMPANY_ASSERTION_CAPABILITY[-1], *COMPANY_GROUP_HOST_TESTS)),
                            ("completion", (REGISTRY_COMPLETION_CAPABILITY[-1],)),
                            ("pricing", (REGISTRY_PRICING_CAPABILITY[-1],)),
                             ("manual-swaps", (COMPANY_ASSERTION_CAPABILITY[-1], MANUAL_SOURCE_SWAP_CAPABILITY[-1])),
                            ("canonical-cutover", CANONICAL_CUTOVER_CAPABILITY),
                             ("naic", NAIC_HOST_TESTS),
                             ("publication-worker", PUBLICATION_WORKER_HOST_TESTS),
                             ("benefit-plans", (*PUBLICATION_WORKER_HOST_TESTS, *BENEFIT_PLAN_HOST_TESTS)),
                             ("manual-location-commands", MANUAL_LOCATION_COMMANDS_HOST_TESTS),
                             ("publication-ptg-runtime", (*PUBLICATION_WORKER_HOST_TESTS, *PUBLICATION_PTG_RUNTIME_HOST_TESTS)),
                             ("provider-plan", PROVIDER_PLAN_HOST_TESTS),
                             ("cms-profile", CMS_PROFILE_HOST_TESTS),
                             ("cms-profile-directory", (*CMS_PROFILE_HOST_TESTS, *CMS_PROFILE_DIRECTORY_HOST_TESTS)),
                             ("managed-detail", (*CMS_PROFILE_HOST_TESTS, *CMS_PROFILE_DIRECTORY_HOST_TESTS, *MANAGED_DETAIL_HOST_TESTS)),
                             ("managed-collection", (*CMS_PROFILE_HOST_TESTS, *CMS_PROFILE_DIRECTORY_HOST_TESTS, *MANAGED_COLLECTION_HOST_TESTS)),
                             ("source-lifecycle", (*PUBLICATION_WORKER_HOST_TESTS, *PUBLICATION_PTG_RUNTIME_HOST_TESTS, *REGISTRY_SOURCE_LIFECYCLE_TESTS)),
                             ("registry-preparation", (REGISTRY_PREPARATION_CAPABILITY[-1],)),
                             ("candidate-custody", (REGISTRY_PREPARATION_CAPABILITY[-1], REGISTRY_CUSTODY_CAPABILITY[-1])),
                             ("managed-pricing-source", (*CMS_PROFILE_HOST_TESTS, *CMS_PROFILE_DIRECTORY_HOST_TESTS,
                                                        *MANAGED_DETAIL_HOST_TESTS, *MANAGED_COLLECTION_HOST_TESTS,
                                                        *MANAGED_PRICING_SOURCE_HOST_TESTS))):
            if (only_kinds is None and kind in dedicated_kinds) or (only_kinds is not None and kind not in only_kinds):
                continue
            members = shard_members_by_kind[kind]
            self.assertEqual(len(members), len(set(members)))
            self.assertCountEqual(members, (*registry_roster, *extras))

    def test_office_completion_routes_require_closed_source_and_complete_native_report(self):
        for family, capability, dependencies, expected_tests in (
            ("custody", REGISTRY_OFFICE_CUSTODY_CAPABILITY, REGISTRY_OFFICE_NEW_DEPENDENCIES[:2],
             (*REGISTRY_PTG_SCOPE_TESTS, REGISTRY_PTG_OFFICE_TEST, REGISTRY_OFFICE_CUSTODY_CAPABILITY[-1])),
            ("preparation", REGISTRY_OFFICE_PREPARATION_CAPABILITY,
             (*REGISTRY_OFFICE_CUSTODY_CAPABILITY, *REGISTRY_OFFICE_NEW_DEPENDENCIES),
             (*REGISTRY_PTG_SCOPE_TESTS, REGISTRY_PTG_OFFICE_TEST, REGISTRY_OFFICE_CUSTODY_CAPABILITY[-1],
              REGISTRY_OFFICE_PREPARATION_CAPABILITY[-1])),
            ("choices", REGISTRY_OFFICE_CHOICES_CAPABILITY,
             (*REGISTRY_OFFICE_CUSTODY_CAPABILITY, *REGISTRY_OFFICE_PREPARATION_CAPABILITY,
              *REGISTRY_OFFICE_NEW_DEPENDENCIES, *REGISTRY_OFFICE_CHOICES_DEPENDENCIES),
             (*REGISTRY_PTG_SCOPE_TESTS, REGISTRY_PTG_OFFICE_TEST, REGISTRY_OFFICE_CUSTODY_CAPABILITY[-1],
              REGISTRY_OFFICE_PREPARATION_CAPABILITY[-1], REGISTRY_OFFICE_CHOICES_CAPABILITY[-1])),
            ("source-reviews", REGISTRY_SOURCE_REVIEWS_CAPABILITY, REGISTRY_SOURCE_REVIEWS_DEPENDENCIES,
             (*REGISTRY_PTG_SCOPE_TESTS, REGISTRY_PTG_OFFICE_TEST)),
            ("coordinator", REGISTRY_OFFICE_COORDINATOR_CAPABILITY, REGISTRY_OFFICE_COORDINATOR_DEPENDENCIES,
             (*REGISTRY_PTG_SCOPE_TESTS, REGISTRY_PTG_OFFICE_TEST, REGISTRY_OFFICE_CUSTODY_CAPABILITY[-1],
              REGISTRY_OFFICE_PREPARATION_CAPABILITY[-1], *REGISTRY_OFFICE_COORDINATOR_CAPABILITY[-4:])),
            ("selection", REGISTRY_OFFICE_SELECTION_CAPABILITY, REGISTRY_OFFICE_SELECTION_DEPENDENCIES,
             (*REGISTRY_PTG_SCOPE_TESTS, REGISTRY_PTG_OFFICE_TEST, REGISTRY_OFFICE_CUSTODY_CAPABILITY[-1],
              REGISTRY_OFFICE_PREPARATION_CAPABILITY[-1], *REGISTRY_OFFICE_COORDINATOR_CAPABILITY[-4:],
              REGISTRY_OFFICE_SELECTION_CAPABILITY[-1])),
        ):
            cases = [("complete", "", ""), ("legacy", "", "")]
            if family == "coordinator":
                cases += [("complete-choices", "", "")]
                cases += [("complete", "", "missing-family:" + path)
                          for path in REGISTRY_OFFICE_COORDINATOR_CAPABILITY[-4:]]
            missing_paths = (*capability[:-1], *dependencies) if family == "custody" else (*capability, *dependencies)
            cases += [("complete", path, "missing") for path in missing_paths]
            triggers = capability if family != "custody" else capability[-1:]
            cases += [("only", path, "") for path in triggers]
            changed_paths = (*capability, *dependencies) if family in {"source-reviews", "coordinator"} else (
                capability if family in {"choices", "selection"} else capability[-1:]
            )
            cases += [("complete", path, stage) for path in changed_paths for stage in
                      ("symlink", "dangling", "dirty", "untracked", "staged")]
            cases += [("complete", "", stage) for stage in
                      ("skip", "missing-family", "duplicate", "pytest", "cleanup")]
            for layout, changed, stage in cases:
                with self.subTest(family=family, layout=layout, changed=changed, stage=stage), tempfile.TemporaryDirectory() as temporary:
                    root = Path(temporary)
                    source, runner, log = root / "source", root / "runner", root / "calls"
                    source.mkdir(); runner.mkdir()
                    selected = (*REGISTRY_PTG_SCOPE_CAPABILITY, *REGISTRY_PTG_OFFICE_CAPABILITY)
                    if layout == "legacy":
                        selected += REGISTRY_OFFICE_CUSTODY_CAPABILITY[:-1]
                        if family == "choices": selected += dependencies
                    if layout.startswith("complete"):
                        selected += (*capability, *dependencies)
                    if layout == "complete-choices":
                        selected += (*REGISTRY_OFFICE_CHOICES_CAPABILITY, *REGISTRY_OFFICE_CHOICES_DEPENDENCIES)
                    if layout == "only": selected += (changed,)
                    for name in selected:
                        if name == changed and stage == "missing": continue
                        path = source / name
                        path.parent.mkdir(parents=True, exist_ok=True); path.touch()
                    if stage in {"symlink", "dangling"}:
                        path = source / changed; path.unlink()
                        path.symlink_to(source / (REGISTRY_PTG_SCOPE_TESTS[0] if stage == "symlink" else "absent"))
                    environment = {**os.environ, "SOURCE_ROOT": str(source), "CI_ROOT": str(ROOT),
                                   "SOURCE_SHA": "a" * 40, "RUNNER_TEMP": str(runner), "CALL_LOG": str(log),
                                   "FAIL_STAGE": stage, "CHANGED_PATH": changed,
                                   "NEW_NATIVE_TEST": REGISTRY_PTG_SCOPE_TESTS[1] if family == "source-reviews" else capability[-1]}
                    script = CHECK_FUNCTIONS + r'''
git() {
  if [[ "$1" = -C ]]; then shift 2; fi
  case "$1" in
    rev-parse) printf '%s\n' "$SOURCE_SHA" ;;
    diff) [[ "$FAIL_STAGE" != dirty && "$FAIL_STAGE" != staged ]] || [[ "${!#}" != "$CHANGED_PATH" ]] ;;
    ls-files) [[ "$FAIL_STAGE" != untracked ]] || [[ "${!#}" != "$CHANGED_PATH" ]] ;;
    *) return 99 ;;
  esac
}
python() { command python3 "$@"; }
install_address_canon_wheel() { printf 'wheel\n' >> "$CALL_LOG"; }
verify_registry_native_wheel() { [[ "$2" = 1 ]]; printf 'exports\n' >> "$CALL_LOG"; }
timeout() {
  [[ "$1 $2 $3 $4 $5 $6" = '--foreground 420s python -m pytest -q' ]] || return 98
  printf 'native\t%s\n' "$*" >> "$CALL_LOG"
  [[ "$FAIL_STAGE" != pytest ]] || return 17
  command python3 - "$@" <<'REPORT'
import os, pathlib, sys, xml.etree.ElementTree as ET
args=sys.argv[1:]; modules=[a for a in args if a.startswith('tests/') and a.endswith('.py')]
stage=os.environ['FAIL_STAGE']; required=os.environ['NEW_NATIVE_TEST']
if stage=='missing-family': modules.remove(required)
if stage.startswith('missing-family:'): modules.remove(stage.split(':',1)[1])
if stage=='duplicate': modules.append(required)
report=ET.Element('testsuites'); suite=ET.SubElement(report,'testsuite',tests=str(len(modules)),skipped='0',errors='0',failures='0')
for module in modules:
    case=ET.SubElement(suite,'testcase',classname=module.removesuffix('.py').replace('/','.'),name='synthetic_native_case')
    if stage=='skip' and module==required: ET.SubElement(case,'skipped')
pathlib.Path(args[-1]).write_bytes(ET.tostring(report))
REPORT
}
rm() { [[ "$FAIL_STAGE" != cleanup ]] || return 23; command rm "$@"; }
run_registry_ptg_scope_postgres postgresql://synthetic/runtime_test
'''
                    result = bash_script(input=script, cwd=source, env=environment,
                                            capture_output=True, text=True, timeout=15, check=False)
                    failed = layout == "only" or bool(stage)
                    expected_status = 17 if stage == "pytest" else 1 if failed else 0
                    self.assertEqual(result.returncode, expected_status, result.stderr)
                    calls = log.read_text().splitlines() if log.exists() else []
                    if changed:
                        self.assertFalse(calls)
                    else:
                        self.assertEqual(calls[:2], ["wheel", "exports"])
                        self.assertEqual(len(calls), 3)
                        arguments = shlex.split(calls[-1].split("\t", 1)[1])
                        actual = [arg for arg in arguments if arg.startswith("tests/") and arg.endswith(".py")]
                        legacy_tests = (expected_tests[:-1] if family == "choices" else
                                        (*REGISTRY_PTG_SCOPE_TESTS, REGISTRY_PTG_OFFICE_TEST))
                        selected_tests = expected_tests
                        if layout == "complete-choices":
                            selected_tests = (*expected_tests[:-4], REGISTRY_OFFICE_CHOICES_CAPABILITY[-1],
                                              *expected_tests[-4:])
                        self.assertEqual(actual, list(selected_tests if layout.startswith("complete") else legacy_tests))
                        self.assertEqual(len(actual), len(set(actual)))
                    leftovers = list(runner.iterdir())
                    if stage == "cleanup":
                        self.assertEqual(len(leftovers), 1)
                        leftovers[0].unlink()
                    self.assertFalse(list(runner.iterdir()))

    def test_registry_report_matches_class_and_parameter_ids_exactly(self):
        validator = CHECK_FUNCTIONS.split('validate_registry_native_report() {\n  python - "$@" <<\'PY\'\n', 1)[1].split("\nPY\n", 1)[0]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            selected, report = root / "nodeids", root / "report.xml"
            selected.write_text("tests/test_sample.py::Example::test_sample['{}'::integer[]]\n")
            report.write_text("<testsuites><testsuite tests='1'><testcase classname='tests.test_sample.Example' "
                              "name=\"test_sample['{}'::integer[]]\"/></testsuite></testsuites>")
            result = subprocess.run([sys.executable, "-c", validator, str(report), str(selected)],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            report.write_text(report.read_text().replace("integer[]", "text[]"))
            result = subprocess.run([sys.executable, "-c", validator, str(report), str(selected)],
                                    capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)

    def test_pricing_native_report_requires_both_exact_parameter_cases(self):
        validator = CHECK_FUNCTIONS.split('validate_registry_native_report() {\n  python - "$@" <<\'PY\'\n', 1)[1].split("\nPY\n", 1)[0]
        module = REGISTRY_PRICING_CAPABILITY[0].removesuffix(".py").replace("/", ".")
        names = ["test_native_same_office_filter_count_page_and_original_claim_grain[" + parameter + "]"
                 for parameter in ("excluded_second_office", "two_selected_offices")]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            selected, report = root / "nodeids", root / "report.xml"
            selected.write_text("".join(REGISTRY_PRICING_CAPABILITY[0] + "::" + name + "\n" for name in names))
            for actual in (names, names[:1], names[::-1] + names[:1], [names[0], names[1].replace("two_selected", "wrong")]):
                with self.subTest(actual=actual):
                    report.write_text("<testsuites><testsuite tests='" + str(len(actual)) + "'>" + "".join(
                        "<testcase classname='" + module + "' name='" + name + "'/>" for name in actual
                    ) + "</testsuite></testsuites>")
                    result = subprocess.run([sys.executable, "-c", validator, str(report), str(selected)],
                                            capture_output=True, text=True, check=False)
                    self.assertEqual(result.returncode == 0, actual == names, result.stderr)

    def test_python_main_rejects_shards_outside_the_six_lane_inventory(self):
        with tempfile.TemporaryDirectory() as temporary:
            environment = {**os.environ, "SOURCE_ROOT": temporary, "CI_ROOT": str(ROOT)}
            for shard in ("", "-1", "6", "00", "1.0", "true"):
                with self.subTest(shard=shard):
                    result = bash_script(input=CHECK_FUNCTIONS + '\nrun_python_main "$INVALID_SHARD"\n',
                        env={**environment, "INVALID_SHARD": shard}, capture_output=True, text=True,
                    )
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertIn("python-main 0|1|2|3|4|5", result.stderr)
                    self.assertEqual(list(Path(temporary).iterdir()), [])

    def test_planfinder_decoder_uses_python_discovery(self):
        offline_paths = (
            *COMPANY_ASSERTION_CAPABILITY[3:5],
            "tests/test_cms_planfinder_workbook_input.py",
            "tests/test_network_registry_cms_prepared_address_copy.py",
            "tests/test_provider_directory_cms_retained_native_layout.py",
            "tests/test_registry_ptg_cohort_authority.py",
            "tests/test_registry_ptg_graph_reader.py",
            "tests/test_registry_ptg_producer_scope.py",
            "tests/test_registry_ptg_scope_engine.py",
            "tests/test_registry_ptg_scope_runtime.py",
            "tests/test_registry_company_approval_fence.py",
            "tests/test_registry_ptg_office_capture.py",
            "tests/test_registry_ptg_office_witness.py",
            *REGISTRY_SOURCE_REVIEWS_CAPABILITY[1:],
            *(path for path in REGISTRY_OFFICE_COORDINATOR_CAPABILITY
              if path.startswith("tests/") and not path.endswith("_postgres.py")),
        )
        native_paths = (
            *REGISTRY_SOURCE_CUSTODY_TESTS, *REGISTRY_REQUIRED_TARGET_TESTS, REGISTRY_ADDRESS_EQUIVALENCE_TEST,
            "tests/test_registry_ptg_cohort_authority_postgres.py",
            "tests/test_registry_ptg_graph_reader_postgres.py",
            "tests/test_registry_ptg_scope_engine_postgres.py",
            REGISTRY_PTG_OFFICE_TEST,
            REGISTRY_PTG_OFFICE_WITNESS_TEST,
            REGISTRY_OFFICE_SELECTION_CAPABILITY[-1],
            REGISTRY_OFFICE_CUSTODY_CAPABILITY[-1], REGISTRY_OFFICE_PREPARATION_CAPABILITY[-1],
            REGISTRY_OFFICE_CHOICES_CAPABILITY[-1], *REGISTRY_OFFICE_COORDINATOR_CAPABILITY[-4:],
            COMPANY_ASSERTION_CAPABILITY[-1], PROFILE_MAINTENANCE_CAPABILITY[-1],
            "tests/test_plan_release_storage_postgres.py",
            "tests/test_plan_release_preparation_pins_postgres.py",
            "tests/test_plan_release_preparation_pin_safety_postgres.py",
            "tests/test_plan_release_preparation_pin_retirement_postgres.py",
            "tests/test_plan_release_read_admission_postgres.py",
        )
        for present in (False, True):
            with self.subTest(present=present), tempfile.TemporaryDirectory() as temporary:
                source_root = Path(temporary)
                (source_root / "tests").mkdir()
                if present:
                    for path in offline_paths:
                        (source_root / path).write_text("def test_offline(): assert True\n")
                    for path in native_paths:
                        (source_root / path).touch()
                call_log = source_root / "calls"
                script = CHECK_FUNCTIONS + r'''
mapfile() { capacity_tests=(tests/test_capacity_placeholder.py); }
prepare_debug_rust_binaries() { :; }
install_address_canon_wheel() { :; }
python() { printf '%s\n' "$*" >> "$CALL_LOG"; }
timeout() { printf 'timeout %s %s\n' "$1" "$2" >> "$CALL_LOG"; shift 2; "$@"; }
for shard in 0 1 2 3 4 5; do run_python_main "$shard"; done
'''
                environment_map = {
                    **os.environ, "SOURCE_ROOT": str(source_root), "CI_ROOT": str(ROOT),
                    "CI_DEPS_READY": "1", "COVERAGE_BASE_SHA": "a" * 40, "CALL_LOG": str(call_log),
                }
                run_result = bash_script(input=script, cwd=source_root, env=environment_map,
                                            capture_output=True, text=True, check=False)
                self.assertEqual(run_result.returncode, 0, run_result.stderr)
                calls = [shlex.split(call) for call in call_log.read_text().splitlines()]
                selections = [call for call in calls if call[:2] == ["-m", "pytest"]]
                self.assertEqual(len(selections), 6)
                for shard, arguments in enumerate(selections):
                    self.assertEqual(arguments[arguments.index("--ci-shard-index") + 1], str(shard))
                    self.assertEqual(arguments[arguments.index("--ci-shard-count") + 1], "6")
                    self.assertIn("scripts.ci.shard_pytest_nodeids", arguments)
                    self.assertEqual(arguments[2:7], ["-q", "-n", "1", "--dist", "loadscope"])
                    self.assertEqual(calls[calls.index(arguments) - 1], ["timeout", "--foreground", "720s"])
                    for path in offline_paths:
                        self.assertNotIn(path, arguments)
                    for path in native_paths:
                        self.assertEqual(arguments.count(path), int(present))
                        if present:
                            self.assertEqual(arguments[arguments.index(path) - 1], "--ignore")
                    self.assertNotIn("--ignore-glob", arguments)
                    self.assertNotIn("-k", arguments)
                    self.assertNotIn("-m", arguments[2:])
                    python_paths = [index for index, argument in enumerate(arguments) if argument.endswith(".py")]
                    self.assertTrue(all(arguments[index - 1] == "--ignore" for index in python_paths))
                    self.assertIn("--cov=process", arguments)
                provenance_calls = [call for call in calls if "write-shard-provenance" in call]
                self.assertEqual(len(provenance_calls), 6)

    def test_company_group_modules_leave_python_discovery_only_with_closed_native_capability(self):
        self._check_optional_native_exclusions()

    def test_managed_pricing_source_leaves_pure_discovery_only_when_complete(self):
        self._check_optional_native_exclusions(only_capability=MANAGED_PRICING_SOURCE_CAPABILITY)

    def test_registry_source_lifecycle_leaves_pure_discovery_only_when_complete(self):
        self._check_optional_native_exclusions(only_capability=REGISTRY_SOURCE_LIFECYCLE_CAPABILITY)

    def test_registry_migration_modules_leave_python_discovery_only_when_complete(self):
        for capability in (REGISTRY_PREPARATION_CAPABILITY, REGISTRY_CUSTODY_CAPABILITY):
            self._check_optional_native_exclusions(only_capability=capability)

    def _check_optional_native_exclusions(self, only_capability=None):
        dedicated_capabilities = (
            MANAGED_PRICING_SOURCE_CAPABILITY, REGISTRY_SOURCE_LIFECYCLE_CAPABILITY,
            REGISTRY_PREPARATION_CAPABILITY, REGISTRY_CUSTODY_CAPABILITY,
        )
        for capability, dependencies, host_tests in (
            (COMPANY_GROUP_CAPABILITY, COMPANY_GROUP_DEPENDENCIES, COMPANY_GROUP_HOST_TESTS),
            (MANUAL_SOURCE_SWAP_CAPABILITY, MANUAL_SOURCE_SWAP_DEPENDENCIES, (MANUAL_SOURCE_SWAP_CAPABILITY[-1],)),
            (CANONICAL_CUTOVER_CAPABILITY, CANONICAL_CUTOVER_DEPENDENCIES, CANONICAL_CUTOVER_CAPABILITY),
            (NAIC_CAPABILITY, NAIC_DEPENDENCIES, NAIC_HOST_TESTS),
            (PUBLICATION_WORKER_CAPABILITY, PUBLICATION_WORKER_DEPENDENCIES, PUBLICATION_WORKER_HOST_TESTS),
            (BENEFIT_PLAN_CAPABILITY, BENEFIT_PLAN_DEPENDENCIES, BENEFIT_PLAN_HOST_TESTS),
            (MANUAL_LOCATION_COMMANDS_CAPABILITY, MANUAL_LOCATION_COMMANDS_DEPENDENCIES, MANUAL_LOCATION_COMMANDS_HOST_TESTS),
            (PUBLICATION_PTG_RUNTIME_CAPABILITY,
             (*PUBLICATION_WORKER_CAPABILITY, *PUBLICATION_WORKER_DEPENDENCIES, *PUBLICATION_PTG_RUNTIME_DEPENDENCIES),
             (*PUBLICATION_WORKER_HOST_TESTS, *PUBLICATION_PTG_RUNTIME_HOST_TESTS)),

            (PROVIDER_PLAN_CAPABILITY, PROVIDER_PLAN_DEPENDENCIES, PROVIDER_PLAN_HOST_TESTS),
            (CMS_PROFILE_CAPABILITY, CMS_PROFILE_DEPENDENCIES, CMS_PROFILE_HOST_TESTS),
            (CMS_PROFILE_DIRECTORY_CAPABILITY, CMS_PROFILE_DIRECTORY_DEPENDENCIES, (*CMS_PROFILE_HOST_TESTS, *CMS_PROFILE_DIRECTORY_HOST_TESTS)),
            (MANAGED_DETAIL_CAPABILITY, MANAGED_DETAIL_REQUIRED, (*CMS_PROFILE_HOST_TESTS, *CMS_PROFILE_DIRECTORY_HOST_TESTS, *MANAGED_DETAIL_HOST_TESTS)),
            (MANAGED_COLLECTION_CAPABILITY, MANAGED_COLLECTION_REQUIRED, (*CMS_PROFILE_HOST_TESTS, *CMS_PROFILE_DIRECTORY_HOST_TESTS, *MANAGED_COLLECTION_HOST_TESTS)),
            (MANAGED_PRICING_SOURCE_CAPABILITY, MANAGED_PRICING_SOURCE_REQUIRED,
             (*CMS_PROFILE_HOST_TESTS, *CMS_PROFILE_DIRECTORY_HOST_TESTS, *MANAGED_DETAIL_HOST_TESTS,
              *MANAGED_COLLECTION_HOST_TESTS, *MANAGED_PRICING_SOURCE_HOST_TESTS)),
            (REGISTRY_SOURCE_LIFECYCLE_CAPABILITY, REGISTRY_SOURCE_LIFECYCLE_DEPENDENCIES,
             (*PUBLICATION_WORKER_HOST_TESTS, *PUBLICATION_PTG_RUNTIME_HOST_TESTS, *REGISTRY_SOURCE_LIFECYCLE_TESTS)),
            (REGISTRY_PREPARATION_CAPABILITY, REGISTRY_PREPARATION_DEPENDENCIES,
             (REGISTRY_PREPARATION_CAPABILITY[-1],)),
            (REGISTRY_CUSTODY_CAPABILITY, REGISTRY_CUSTODY_DEPENDENCIES,
             (REGISTRY_PREPARATION_CAPABILITY[-1], REGISTRY_CUSTODY_CAPABILITY[-1])),
        ):
            if ((only_capability is None and capability in dedicated_capabilities)
                    or (only_capability is not None and capability != only_capability)):
                continue
            required = (*capability, *dependencies)
            cases = [("legacy", "", ""), ("complete", "", "")]
            if capability == REGISTRY_SOURCE_LIFECYCLE_CAPABILITY:
                cases.append(("legacy_bridge", "", ""))
            missing_paths = dependencies if capability == CANONICAL_CUTOVER_CAPABILITY else required
            if capability == MANUAL_LOCATION_COMMANDS_CAPABILITY:
                missing_paths = (*capability[:-1], *dependencies)
            cases += [("complete", path, "missing") for path in missing_paths]
            cases += [("only", path, "") for path in (capability[-1:] if capability == MANUAL_LOCATION_COMMANDS_CAPABILITY else capability)]
            cases += [("complete", path, stage) for path in capability
                      for stage in ("symlink", "dangling", "dirty", "staged", "untracked")]
            if capability == REGISTRY_SOURCE_LIFECYCLE_CAPABILITY:
                cases += [("complete", REGISTRY_SOURCE_LIFECYCLE_TESTS[-1], stage)
                          for stage in ("symlink", "dangling", "dirty", "staged", "untracked")]
            with tempfile.TemporaryDirectory() as temporary, ThreadPoolExecutor(max_workers=4) as pool:
                def run(indexed_case, required=required):
                    index, (layout, changed, stage) = indexed_case
                    root = Path(temporary) / str(index)
                    source, log = root / "source", root / "calls"
                    try:
                        source.mkdir(parents=True)
                        selected = ((*COMPANY_ASSERTION_CAPABILITY, *MANUAL_LOCATION_COMMANDS_CAPABILITY[:1]) if layout == "legacy" else
                                    (REGISTRY_SOURCE_LIFECYCLE_TESTS[-1],) if layout == "legacy_bridge" else
                                    (changed,) if layout == "only" else required)
                        for name in selected:
                            if name == changed and stage == "missing":
                                continue
                            path = source / name
                            path.parent.mkdir(parents=True, exist_ok=True)
                            path.touch()
                        if stage in {"symlink", "dangling"}:
                            path = source / changed
                            path.unlink()
                            path.symlink_to(source / (COMPANY_ASSERTION_CAPABILITY[0] if stage == "symlink" else "absent"))
                        environment = {
                            **os.environ, "SOURCE_ROOT": str(source), "CI_ROOT": str(ROOT),
                            "CI_DEPS_READY": "1", "COVERAGE_BASE_SHA": "a" * 40,
                            "CALL_LOG": str(log), "CHANGED_PATH": changed, "FAIL_STAGE": stage,
                        }
                        script = CHECK_FUNCTIONS + r'''
    git() {
      if [[ "$1" = -C ]]; then shift 2; fi
      case "$1" in
        diff)
          [[ "${!#}" != "$CHANGED_PATH" ]] && return 0
          [[ "$FAIL_STAGE" != dirty ]] || return 1
          [[ "$FAIL_STAGE" != staged || " $* " != *" HEAD "* ]]
          ;;
        ls-files) [[ "$FAIL_STAGE" != untracked ]] || [[ "${!#}" != "$CHANGED_PATH" ]] ;;
        *) return 99 ;;
      esac
    }
    mapfile() { capacity_tests=(tests/test_capacity_placeholder.py); }
    prepare_debug_rust_binaries() { printf 'build\n' >> "$CALL_LOG"; }
    install_address_canon_wheel() { :; }
    python() { printf '%s\n' "$*" >> "$CALL_LOG"; }
    timeout() { shift 2; "$@"; }
    for shard in 0 1 2 3 4 5; do run_python_main "$shard" || exit 1; done
    '''
                        result = bash_script(input=script, cwd=source, env=environment,
                                                capture_output=True, text=True, timeout=30, check=False)
                    except (OSError, subprocess.SubprocessError) as error:
                        result = error
                    return log, result

                for (layout, changed, stage), (log, result) in zip(
                        cases, pool.map(run, enumerate(cases)), strict=True):
                    with self.subTest(layout=layout, changed=changed, stage=stage):
                        if isinstance(result, (OSError, subprocess.SubprocessError)):
                            raise result
                        rejected = bool(changed)
                        self.assertEqual(result.returncode, int(rejected), result.stderr)
                        calls = [shlex.split(line) for line in log.read_text().splitlines()] if log.exists() else []
                        if rejected:
                            self.assertFalse(calls)
                            continue
                        runs = [arguments for arguments in calls if arguments[:2] == ["-m", "pytest"]]
                        self.assertEqual(len(runs), 6)
                        for shard, arguments in enumerate(runs):
                            self.assertEqual(arguments[arguments.index("--ci-shard-index") + 1], str(shard))
                            self.assertEqual(arguments[arguments.index("--ci-shard-count") + 1], "6")
                            if capability == MANAGED_PRICING_SOURCE_CAPABILITY:
                                self.assertNotIn(MANAGED_PRICING_SOURCE_CAPABILITY[1], arguments)
                            for path in host_tests:
                                self.assertEqual(arguments.count(path), int(layout == "complete"))
                                if layout == "complete":
                                    self.assertEqual(arguments[arguments.index(path) - 1], "--ignore")
                            if capability in (PUBLICATION_WORKER_CAPABILITY, PUBLICATION_PTG_RUNTIME_CAPABILITY):
                                for path in PUBLICATION_WORKER_CAPABILITY[4:6]:
                                    self.assertNotIn(path, arguments)
                            if capability == MANAGED_COLLECTION_CAPABILITY:
                                for path in capability[2:-1]:
                                    self.assertNotIn(path, arguments)
                            self.assertNotIn("-k", arguments)
                            self.assertNotIn("-m", arguments[2:])

    def test_completed_coverage_compacts_before_provenance_and_failure_stops_publication(self):
        for producer in ("run_python_main 0", "run_capacity", "run_postgres core-services",
                         "run_postgres core-imports", "run_postgres core-imports-2", "run_postgres core-snapshots-2"):
            for is_failure in (False, True):
                with self.subTest(producer=producer, failure=is_failure), tempfile.TemporaryDirectory() as temporary:
                    root = Path(temporary)
                    log = root / "calls"
                    log.touch()
                    script = CHECK_FUNCTIONS + r'''
install_python_dependencies() { :; }
install_address_canon_wheel() { :; }
prepare_debug_rust_binaries() { :; }
wait_for_service() { :; }
prepare_postgres() { :; }
run_core_postgres() { printf 'pytest\n' >> "$CALL_LOG"; }
mapfile() { capacity_tests=(tests/test_placeholder.py); }
require_base_sha() { COVERAGE_BASE_SHA=synthetic; }
timeout() {
  case "$*" in
    *compact_coverage.py*)
      test "$4" = "$CI_ROOT/scripts/healthcare/compact_coverage.py"
      test "$5" = "$COVERAGE_FILE"
      printf 'compact\n' >> "$CALL_LOG"
      return "$COMPACTION_STATUS" ;;
    *write-shard-provenance*)
      [[ -z "$EXPECTED_SHARD" || "$*" = *"--shard $EXPECTED_SHARD "* ]]
      printf 'provenance\n' >> "$CALL_LOG" ;;
    *pytest*) printf 'pytest\n' >> "$CALL_LOG" ;;
  esac
}
'''
                    environment = {
                        **os.environ, "SOURCE_ROOT": str(root), "CI_ROOT": str(ROOT),
                        "CALL_LOG": str(log), "CI_DEPS_READY": "1", "COVERAGE_FILE": str(root / ".coverage"),
                        "COMPACTION_STATUS": "17" if is_failure else "0",
                        "EXPECTED_SHARD": producer.removeprefix("run_postgres ") if producer.startswith("run_postgres ") else "",
                    }
                    result = bash_script(input=script + producer, env=environment,
                                            capture_output=True, text=True, timeout=10, check=False)
                    self.assertEqual(result.returncode, 17 if is_failure else 0, result.stderr)
                    self.assertEqual(log.read_text().splitlines(),
                                     ["pytest", "compact"] if is_failure else ["pytest", "compact", "provenance"])

    def test_registry_address_equivalence_owns_database_and_admits_exact_bounded_report(self):
        cases = [(lane, present, "") for lane in (
            "directory-address", "directory-source", "directory-source-2", "directory-storage", "all",
        ) for present in (False, True)]
        cases += [("directory-address", True, stage) for stage in (
            "create", "pytest", "drop", "report-cleanup", "skipped", "error", "failure", "summary-skipped",
            "no-tests", "bad-count", "wrong-classname", "wrong-name", "duplicate-case", "empty-report",
            "invalid-report", "large-report", "missing-original", "missing-portability", "extra-case",
            "legacy-inventory", "legacy-no-tests", "legacy-extra-case", "legacy-skipped", "legacy-duplicate-case",
        )]
        for lane, present, failure in cases:
            with self.subTest(lane=lane, present=present, failure=failure), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                source, runner = root / "source", root / "runner"
                (source / "tests").mkdir(parents=True)
                runner.mkdir()
                if present:
                    names = ["test_native_copy_preserves_receipts_and_rejects_drift"]
                    if not failure.startswith("legacy-"):
                        names.append("test_named_and_old_receipts_survive_copy_and_refuse_layout_drift")
                    (source / REGISTRY_ADDRESS_EQUIVALENCE_TEST).write_text(
                        "".join(f"async def {name}():\n    pass\n" for name in names),
                    )
                log, lifecycle = root / "calls", root / "lifecycle"
                log.touch()
                lifecycle.touch()
                timeout_command = root / "timeout"
                timeout_command.write_text(f"#!{sys.executable}\n" + r'''
import json, os, pathlib, sys
import xml.etree.ElementTree as ET
arguments = sys.argv[1:]
if os.environ["EQUIVALENCE_TEST"] not in arguments:
    sys.exit(0)
record = dict(arguments=arguments, dsn=os.environ.get("REGISTRY_ADDRESS_EQUIVALENCE_TEST_DSN"),
              database=os.environ.get("HLTHPRT_DB_DATABASE"), alias=os.environ.get("DB_SCHEMA"),
              override=os.environ.get("HLTHPRT_DB_DATABASE_OVERRIDE"),
              coverage=os.environ.get("COVERAGE_FILE"), addopts=os.environ.get("PYTEST_ADDOPTS"))
with open(os.environ["CALL_LOG"], "a") as output:
    output.write(json.dumps(record) + "\n")
stage = os.environ["FAIL_STAGE"]
if stage == "pytest":
    sys.exit(17)
path = pathlib.Path(arguments[arguments.index("--junitxml") + 1])
if stage in ("empty-report", "invalid-report", "large-report"):
    path.write_text({"empty-report":"", "invalid-report":"<invalid", "large-report":"x"*(16*1024*1024+1)}[stage])
else:
    names = ["test_native_copy_preserves_receipts_and_rejects_drift",
             "test_named_and_old_receipts_survive_copy_and_refuse_layout_drift"]
    if stage.startswith("legacy-"):
        names = names[:1]
        stage = stage.removeprefix("legacy-")
    if stage == "no-tests":
        names = []
    elif stage == "missing-original":
        names = names[1:]
    elif stage == "missing-portability":
        names = names[:1]
    elif stage == "duplicate-case":
        names = [names[0], names[0]]
    elif stage == "extra-case":
        names.append("test_unrequested_case")
    report = ET.Element("testsuites")
    suite = ET.SubElement(report, "testsuite", tests=str(len(names) + (stage == "bad-count")),
                          skipped="1" if stage == "summary-skipped" else "0", errors="0", failures="0")
    for name in names:
        case = ET.SubElement(suite, "testcase",
            classname="wrong" if stage == "wrong-classname" else "tests.test_network_cms_registry_address_equivalence_postgres",
            name="wrong" if stage == "wrong-name" else name)
        if stage in ("skipped", "error", "failure"):
            ET.SubElement(case, stage)
    ET.ElementTree(report).write(path, encoding="utf-8")
''')
                timeout_command.chmod(0o755)
                script = CHECK_FUNCTIONS + r'''
python() { command python3 "$@"; }
install_address_canon_wheel() { :; }
create_test_database() {
  if [[ "$1" = hc_address_equivalence_* ]]; then
    printf 'create:%s\n' "$1" >> "$LIFECYCLE"
    [ "$FAIL_STAGE" != create ] || return 17
  fi
}
drop_test_database() {
  if [[ "$1" = hc_address_equivalence_* ]]; then
    test "$PGDATABASE" = postgres
    printf 'drop:%s\n' "$1" >> "$LIFECYCLE"
    [ "$FAIL_STAGE" != drop ] || return 7
  fi
}
rm() {
  if [[ "$FAIL_STAGE" = report-cleanup && "${!#}" = *"/healthcare-registry-address-equivalence."* ]]; then return 23; fi
  command rm "$@"
}
run_provider_directory_postgres postgresql://synthetic/test "$ROUTE_LANE"
test "$DB_SCHEMA:$HLTHPRT_DB_DATABASE_OVERRIDE" = sentinel:sentinel
test -z "${REGISTRY_ADDRESS_EQUIVALENCE_TEST_DSN:-}"
'''
                environment = {
                    **os.environ, "SOURCE_ROOT": str(source), "CI_ROOT": str(ROOT), "RUNNER_TEMP": str(runner),
                    "PATH": str(root) + os.pathsep + os.environ["PATH"], "CALL_LOG": str(log),
                    "LIFECYCLE": str(lifecycle), "FAIL_STAGE": failure, "ROUTE_LANE": lane,
                    "EQUIVALENCE_TEST": REGISTRY_ADDRESS_EQUIVALENCE_TEST, "DB_SCHEMA": "sentinel",
                    "HLTHPRT_DB_DATABASE_OVERRIDE": "sentinel", "HLTHPRT_DB_USER": "postgres",
                    "HLTHPRT_DB_PASSWORD": "synthetic", "HLTHPRT_DB_HOST": "127.0.0.1", "HLTHPRT_DB_PORT": "5432",
                    "COVERAGE_FILE": str(root / ".coverage.native"),
                    "PYTEST_ADDOPTS": "--cov=process --cov-branch --cov-append --cov-report=",
                }
                environment.pop("REGISTRY_ADDRESS_EQUIVALENCE_TEST_DSN", None)
                result = bash_script(input=script, env=environment, capture_output=True, text=True,
                                        timeout=30, check=False)
                expected = 17 if failure in ("create", "pytest") else 1 if failure and failure != "legacy-inventory" else 0
                self.assertEqual(result.returncode, expected, result.stderr)
                selected = present and lane in ("directory-address", "all")
                calls = [json.loads(line) for line in log.read_text().splitlines()]
                self.assertEqual(len(calls), int(selected and failure != "create"))
                if calls:
                    call = calls[0]
                    database = call["database"]
                    self.assertRegex(database, r"^hc_address_equivalence_[0-9a-f]{32}$")
                    self.assertEqual(call["dsn"], f"postgresql+asyncpg://postgres:synthetic@127.0.0.1:5432/{database}")
                    self.assertIsNone(call["alias"])
                    self.assertIsNone(call["override"])
                    self.assertEqual(call["coverage"], environment["COVERAGE_FILE"])
                    self.assertEqual(call["addopts"], environment["PYTEST_ADDOPTS"])
                    self.assertEqual(call["arguments"][:7], ["--foreground", "420s", "python", "-m", "pytest", "-q",
                                                           REGISTRY_ADDRESS_EQUIVALENCE_TEST])
                    self.assertEqual(call["arguments"][7], "--junitxml")
                    self.assertEqual(Path(call["arguments"][8]).parent, runner)
                events = lifecycle.read_text().splitlines()
                self.assertEqual(len(events), 2 if selected else 0)
                if selected:
                    self.assertEqual(events[0].removeprefix("create:"), events[1].removeprefix("drop:"))
                leftovers = list(runner.iterdir())
                if failure == "report-cleanup":
                    self.assertEqual(len(leftovers), 1)
                    leftovers[0].unlink()
                else:
                    self.assertFalse(leftovers)

    def test_cms_native_coverage_routes_and_owns_required_fixture_environments(self):
        serving_tests = (
            "tests/test_provider_directory_global_serving_migration_postgres.py",
            "tests/test_provider_directory_held_owner_binding_postgres.py",
            "tests/test_provider_directory_profile_historical_capacity_postgres.py",
            "tests/test_provider_directory_serving_capacity_migration_postgres.py",
            "tests/test_provider_directory_serving_read_catalog_postgres.py",
            "tests/test_provider_directory_serving_recovery_postgres.py",
            "tests/test_provider_directory_artifact_logical_revision_postgres.py",
        )
        routes = {
            "registry-19": (
                "tests/test_cms_npd_admission_postgres.py",
            ),
            "registry-12": (
                "tests/test_cms_npd_candidate_coverage_postgres.py",
                "tests/test_cms_npd_intake_postgres.py",
                "tests/test_provider_directory_cms_retained_relations_postgres.py",
            ),
            "directory-source-2": (
                "tests/test_cms_capacity_preflight_receipt_migration.py",
                "tests/test_provider_directory_cms_preflight_postgres.py",
                "tests/test_provider_directory_cms_wal_budget_postgres.py",
            ),
            "directory-storage": (
                "tests/test_provider_directory_cms_execution_settings_postgres.py",
                "tests/test_provider_directory_cms_replay_postgres.py",
                "tests/test_provider_directory_cms_serving_bounds_postgres.py",
                "tests/test_provider_directory_cms_capacity_ledger.py::test_native_two_purposes_share_one_run_and_reject_conflicts",
                "tests/test_provider_directory_prepared_bundle.py::test_prepared_bundle_obeys_outer_commit_and_rollback",
            ),
            "directory-address": (
                "tests/test_entity_address_candidate_preparation_postgres.py",
                "tests/test_entity_address_preparation_admission_postgres.py",
                "tests/test_entity_address_preparation_ownership_postgres.py",
                "tests/test_entity_address_prepared_archive.py::test_real_coordinate_read_preserves_incumbent_archive",
                "tests/test_entity_address_semantic_date.py::test_backdated_freshness_uses_inclusive_pinned_boundary",
                "tests/test_entity_address_semantic_date.py::test_missing_overlay_time_is_stable_across_session_timezones",
                "tests/test_provider_directory_practitioner_address_overlay_db.py",
                "tests/test_provider_directory_cms_archive_postgres.py",
                "tests/test_provider_directory_cms_native_inputs_postgres.py",
                "tests/test_provider_directory_cms_native_layout_postgres.py",
                "tests/test_provider_directory_cms_native_projection_postgres.py",
                "tests/test_provider_directory_cms_overlay_projection_postgres.py",
                "tests/test_provider_directory_cms_preparation.py::test_native_scope_loads_all_heaps_before_indexes_and_exposure",
                "tests/test_provider_directory_cms_preparation.py::test_native_cleanup_preserves_replacement_oid",
                "tests/test_openaddresses_native_batch_postgres.py",
                "tests/test_provider_directory_dataset_rehydrate_db.py",
                "tests/test_provider_directory_proof_store_db.py",
                "tests/test_provider_directory_dataset_resource_mutation_fence_db.py",
                *serving_tests,
            ),
            "registry-18": (
                "tests/test_provider_directory_semantic_proof_v3_db.py",
                "tests/test_provider_directory_semantic_proof_v3_fences_db.py",
                "tests/test_provider_directory_semantic_candidate_proof_v3_db.py",
            ),
            "registry-39": (
                "tests/test_provider_directory_organization_union_v4_db.py",
                "tests/test_provider_directory_organization_candidate_proof_v4_db.py",
                "tests/test_provider_directory_organization_partition_v4_db.py",
                "tests/test_provider_directory_organization_partition_v4_fences_db.py",
            ),
            "profile-storage": (
                "tests/test_provider_directory_capacity_reservation_snapshot_postgres.py",
                "tests/test_provider_directory_capacity_reservation_snapshot_api_postgres.py",
                "tests/test_provider_directory_profile_receipt_guard_postgres.py",
                "tests/test_provider_directory_profile_serving_receipt_postgres.py",
                "tests/test_provider_profile_snapshot_postgres.py",
                "tests/test_provider_profile_snapshot_receipt_postgres.py",
                "tests/test_provider_directory_profile_selection_desired_db.py",
                "tests/test_provider_directory_profile_desired_snapshot_postgres.py",
                "tests/test_provider_directory_publication_liveness_postgres.py",
            ),
            "profile-publication": (
                "tests/test_cms_doctors_preparation_postgres.py",
                "tests/test_cms_doctors_dual_owner_postgres.py",
                "tests/test_cms_doctors_preparation_seal_postgres.py",
                "tests/test_cms_doctors_source_provenance_postgres.py",
                "tests/test_entity_address_prepared_doctors_postgres.py",
                "tests/test_provider_profile_detail_load_postgres.py",
                "tests/test_cms_archive_publication_postgres.py",
                "tests/test_cms_serving_publication_postgres.py",
                "tests/test_entity_address_serving_receipt_postgres.py",
                "tests/test_provider_directory_cms_serving_receipt_postgres.py",
            ),
            "registry-24": (
                "tests/test_entity_address_prepared_doctors_postgres.py::test_source_ranges_and_geo_use_prepared_doctors_until_exact_native_apply",
            ),
            "registry-13": (
                "tests/test_entity_address_prepared_doctors_postgres.py::test_source_backend_rejects_replacement_and_releases_locks_after_cancellation",
            ),
            "registry-20": (
                "tests/test_provider_directory_profile_failed_cleanup_postgres.py",
                "tests/test_provider_directory_profile_initial_migration.py::test_native_initial_receipt_guards",
                "tests/test_provider_directory_import_run_guards.py::test_native_complete_guard_catalog_and_ordinary_update",
                "tests/test_provider_directory_profile_initial_cleanup_postgres.py",
                "tests/test_provider_directory_profile_initial_reader_postgres.py",
                "tests/test_provider_directory_profile_initial_cutover_postgres.py",
                "tests/test_provider_directory_profile_initial_replay.py",
            ),
        }
        # Registry shards that carry provider-profile blocks route through the profile family function.
        profile_lanes = {"profile-storage", "profile-publication", "registry-24", "registry-13", "registry-20"}
        all_paths = tuple(path for paths in routes.values() for path in paths)
        legacy_cleanup = "tests/test_provider_directory_cms_preparation.py::test_native_cleanup_preserves_replacement_oid"
        named_cleanup = "tests/test_provider_directory_cms_preparation.py::test_native_cleanup_uses_named_admission_after_snapshot_copy"
        cms_paths = set(routes["registry-19"] + routes["registry-12"] + routes["directory-source-2"]
                        + routes["profile-publication"] + routes["registry-24"] + routes["registry-13"] + routes["registry-20"]
                        + routes["directory-address"][7:] + routes["registry-18"] + routes["registry-39"]
                        + routes["profile-storage"][:4])
        cms_paths.add(named_cleanup)
        entities_paths = set(routes["profile-storage"][4:6])
        cms_paths -= set(serving_tests)
        entities_paths.update(serving_tests)
        cases = [
            (lane, present, "", "", 0)
            for lane, paths in routes.items()
            for present in (all_paths, (), (paths[-1],))
        ]
        cases += [(lane, all_paths, paths[-1], "", 17) for lane, paths in routes.items()]
        cases += [("registry-20", (path,), "", "", 0)
                  for path in routes["registry-20"][-7:]]
        cases += [("registry-20", all_paths, path, "", 17)
                  for path in routes["registry-20"][-7:-1]]
        cases += [
            (lane, all_paths, "", cleanup, expected)
            for lane in ("directory-address", "profile-publication", "profile-storage")
            for cleanup, expected in (("create", 17), ("drop", 1), ("artifact", 1))
        ]
        cases += [
            ("profile-storage", all_paths, routes["profile-storage"][index], "", 17)
            for index in (0, 4)
        ]
        cases += [
            ("profile-storage", (routes["profile-storage"][4],), "", cleanup, expected)
            for cleanup, expected in (("create", 17), ("drop", 1))
        ]
        cases.append(("directory-address", tuple(named_cleanup if path == legacy_cleanup else path for path in all_paths),
                      "", "", 0))
        for lane, present, failure, cleanup_failure, expected in cases:
            with self.subTest(lane=lane, present=len(present), failure=failure, cleanup=cleanup_failure):
                with tempfile.TemporaryDirectory() as temporary:
                    root = Path(temporary)
                    source = root / "source"
                    (source / "tests").mkdir(parents=True)
                    for path in present:
                        (source / path.split("::", 1)[0]).touch()
                    if named_cleanup in present:
                        (source / named_cleanup.split("::", 1)[0]).write_text(
                            "async def test_native_cleanup_uses_named_admission_after_snapshot_copy():\n    pass\n",
                        )
                    calls_path, lifecycle = root / "calls", root / "lifecycle"
                    calls_path.touch()
                    lifecycle.touch()
                    command = root / "timeout"
                    command.write_text(f"#!{sys.executable}\n" + '''
import json, os, pathlib, sys
arguments = sys.argv[1:]
tracked = json.loads(os.environ["NATIVE_TEST_PATHS"])
selected = [path for path in arguments if path in tracked]
if selected:
    for path in selected:
        if not pathlib.Path(path.split("::", 1)[0]).is_file():
            sys.exit(4)
    artifact = os.environ.get("HLTHPRT_CMS_NPD_ADMISSION_TEST_ARTIFACT_ROOT")
    record = {"arguments": arguments, "selected": selected,
              "database": os.environ.get("HLTHPRT_DB_DATABASE"),
              "override": os.environ.get("HLTHPRT_DB_DATABASE_OVERRIDE"),
              "dsn": os.environ.get("HLTHPRT_CMS_NPD_ADMISSION_TEST_DSN"),
              "entities_dsn": os.environ.get("HLTHPRT_DIRECTORY_ENTITIES_TEST_DSN"),
              "openaddresses_dsn": os.environ.get("HLTHPRT_OPENADDRESSES_BATCH_POSTGRES_DSN"),
              "schema_alias": os.environ.get("DB_SCHEMA"),
              "schema": os.environ.get("HLTHPRT_DB_SCHEMA"),
              "allow_schema": os.environ.get("HLTHPRT_PROVIDER_DIRECTORY_PROFILE_ALLOW_SCHEMA_TESTS"),
              "artifact": artifact, "artifact_exists": bool(artifact and pathlib.Path(artifact).is_dir()),
              "coverage_file": os.environ.get("COVERAGE_FILE"),
              "pytest_addopts": os.environ.get("PYTEST_ADDOPTS")}
    with open(os.environ["CALL_LOG"], "a") as output:
        output.write(json.dumps(record) + "\\n")
    if artifact and os.environ["CLEANUP_FAILURE"] == "artifact":
        pathlib.Path(artifact, "unfinished-fixture").touch()
    if os.environ["FAIL_FILE"] in selected:
        sys.exit(17)
''')
                    command.chmod(0o755)
                    environment = {
                        **os.environ, "SOURCE_ROOT": str(source), "CI_ROOT": str(ROOT),
                        "RUNNER_TEMP": str(root), "CALL_LOG": str(calls_path), "LIFECYCLE": str(lifecycle),
                        "PATH": str(root) + os.pathsep + os.environ["PATH"],
                        "NATIVE_TEST_PATHS": json.dumps((*all_paths, named_cleanup)), "FAIL_FILE": failure,
                        "CLEANUP_FAILURE": cleanup_failure, "DB_SCHEMA": "stale_alias",
                        "HLTHPRT_DB_SCHEMA": "mrf", "HLTHPRT_DB_DATABASE": "native_directory_test_runner",
                        "HLTHPRT_DB_DATABASE_OVERRIDE": "wrong_database", "HLTHPRT_DB_USER": "postgres",
                        "HLTHPRT_DB_PASSWORD": "synthetic", "HLTHPRT_DB_HOST": "127.0.0.1",
                        "HLTHPRT_DB_PORT": "5432", "COVERAGE_FILE": str(root / ".coverage.native"),
                        "PYTEST_ADDOPTS": "--cov=process --cov-branch --cov-append --cov-report=",
                    }
                    for name in ("HLTHPRT_CMS_NPD_ADMISSION_TEST_DSN", "HLTHPRT_CMS_NPD_ADMISSION_TEST_ARTIFACT_ROOT",
                                 "HLTHPRT_DIRECTORY_ENTITIES_TEST_DSN",
                                 "HLTHPRT_OPENADDRESSES_BATCH_POSTGRES_DSN",
                                 "HLTHPRT_PROVIDER_DIRECTORY_PROFILE_ALLOW_SCHEMA_TESTS"):
                        environment.pop(name, None)
                    function = "run_provider_profile_postgres" if lane in profile_lanes else "run_provider_directory_postgres"
                    script = CHECK_FUNCTIONS + r'''
install_address_canon_wheel() { :; }
create_test_database() {
  printf 'create:%s\n' "$1" >> "$LIFECYCLE"
  if [[ ( "$1" = hc_cms_admission_test_* || "$1" = hc_directory_entities_* ) && "$CLEANUP_FAILURE" = create ]]; then return 17; fi
}
drop_test_database() {
  if [[ "$1" = hc_cms_admission_test_* || "$1" = hc_directory_entities_* ]]; then test "$PGDATABASE" = postgres; fi
  printf 'drop:%s\n' "$1" >> "$LIFECYCLE"
  if [[ ( "$1" = hc_cms_admission_test_* || "$1" = hc_directory_entities_* ) && "$CLEANUP_FAILURE" = drop ]]; then return 7; fi
}
''' + f'\npython() {{ command python3 "$@"; }}\ngit() {{ :; }}\n{function} postgresql://synthetic/native_directory_test_runner {lane}\n' + r'''
test "$DB_SCHEMA:$HLTHPRT_DB_DATABASE_OVERRIDE" = stale_alias:wrong_database
test "$HLTHPRT_DB_DATABASE" = native_directory_test_runner
test -z "${HLTHPRT_CMS_NPD_ADMISSION_TEST_DSN:-}"
test -z "${HLTHPRT_CMS_NPD_ADMISSION_TEST_ARTIFACT_ROOT:-}"
test -z "${HLTHPRT_DIRECTORY_ENTITIES_TEST_DSN:-}"
test -z "${HLTHPRT_OPENADDRESSES_BATCH_POSTGRES_DSN:-}"
test -z "${HLTHPRT_PROVIDER_DIRECTORY_PROFILE_ALLOW_SCHEMA_TESTS:-}"
'''
                    result = bash_script(input=script, env=environment, capture_output=True, text=True, timeout=30)
                    self.assertEqual(result.returncode, expected, result.stderr)
                    calls = [json.loads(line) for line in calls_path.read_text().splitlines()]
                    observed = [path for call in calls for path in call["selected"]]
                    if not expected:
                        expected_paths = [path for path in routes[lane] if (source / path.split("::", 1)[0]).exists()]
                        if named_cleanup in present:
                            expected_paths = [named_cleanup if path == legacy_cleanup else path for path in expected_paths]
                        self.assertEqual(observed, expected_paths)
                    elif failure:
                        self.assertIn(failure, observed)
                    for call in calls:
                        self.assertEqual(call["arguments"][:6], ["--foreground", "420s", "python", "-m", "pytest", "-q"])
                        self.assertIsNone(call["schema_alias"])
                        self.assertIsNone(call["override"])
                        self.assertEqual(call["schema"], "mrf")
                        self.assertEqual(call["coverage_file"], environment["COVERAGE_FILE"])
                        self.assertEqual(call["pytest_addopts"], environment["PYTEST_ADDOPTS"])
                        dsn_prefix = (f"postgresql+asyncpg://{environment['HLTHPRT_DB_USER']}:"
                                      f"{environment['HLTHPRT_DB_PASSWORD']}@{environment['HLTHPRT_DB_HOST']}:"
                                      f"{environment['HLTHPRT_DB_PORT']}/")
                        selected = set(call["selected"])
                        heavy_prefix = "tests/test_entity_address_prepared_doctors_postgres.py"
                        exclusions = [argument for argument in call["arguments"] if argument.startswith("--deselect=")]
                        if heavy_prefix in selected:
                            self.assertEqual(exclusions, [
                                f"--deselect={heavy_prefix}::test_source_ranges_and_geo_use_prepared_doctors_until_exact_native_apply",
                                f"--deselect={heavy_prefix}::test_source_backend_rejects_replacement_and_releases_locks_after_cancellation",
                            ])
                        else:
                            self.assertFalse(exclusions)
                        if "tests/test_openaddresses_native_batch_postgres.py" in selected:
                            self.assertEqual(
                                call["openaddresses_dsn"], "postgresql://synthetic/native_directory_test_runner",
                            )
                        if selected & cms_paths:
                            self.assertTrue(selected <= cms_paths)
                            self.assertRegex(call["database"], r"^hc_cms_admission_test_[0-9a-f]{32}$")
                            self.assertEqual(call["dsn"], dsn_prefix + call["database"])
                            self.assertTrue(call["artifact_exists"])
                            self.assertIsNone(call["entities_dsn"])
                        elif selected & entities_paths:
                            self.assertTrue(selected <= entities_paths)
                            self.assertRegex(call["database"], r"^hc_directory_entities_[0-9a-f]{32}$")
                            self.assertEqual(call["entities_dsn"], dsn_prefix + call["database"])
                            self.assertIsNone(call["artifact"])
                            self.assertIsNone(call["dsn"])
                        else:
                            self.assertEqual(call["database"], "native_directory_test_runner")
                            self.assertEqual(call["allow_schema"], "1" if lane == "profile-storage" else None)
                            self.assertIsNone(call["dsn"])
                            self.assertIsNone(call["entities_dsn"])
                            self.assertIsNone(call["artifact"])
                    events = lifecycle.read_text().splitlines()
                    self.assertEqual(
                        [event.removeprefix("create:") for event in events if event.startswith("create:")],
                        [event.removeprefix("drop:") for event in events if event.startswith("drop:")],
                    )
                    leftovers = set(root.iterdir()) - {source, command, calls_path, lifecycle}
                    if cleanup_failure == "artifact":
                        self.assertEqual(len(leftovers), 1)
                        artifact = leftovers.pop()
                        self.assertEqual([path.name for path in artifact.iterdir()], ["unfinished-fixture"])
                        (artifact / "unfinished-fixture").unlink()
                        artifact.rmdir()
                    else:
                        self.assertFalse(leftovers)

    def test_postgres_native_wheel_install_order(self):
        cases = [("directory-source", "build", ""), ("provider-directory", "build", ""),
                 ("directory-source", "build", "build"), ("directory-source", "build", "install"),
                 ("directory-source", "reuse", ""), ("provider-directory", "reuse", ""),
                 ("directory-source", "reuse", "digest"), ("directory-source", "reuse", "install")]
        cases += [("core-services", mode, failure) for mode, failure in (
            ("build", ""), ("reuse", ""), ("reuse", "digest"), ("reuse", "install"),
        )]
        for lane, mode, failure in cases:
            with self.subTest(lane=lane, mode=mode, failure=failure), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                source_root, runner = root / "source", root / "runner"
                (source_root / "support/ptg2_scanner").mkdir(parents=True)
                (source_root / "tests").mkdir()
                (source_root / "tests/test_cms_npd_admission_postgres.py").touch()
                if lane == "core-services":
                    (source_root / "tests/test_mrf_publication_receipt_postgres.py").touch()
                runner.mkdir()
                calls_path = root / "calls"
                environment_by_name = {
                    **os.environ, "SOURCE_ROOT": str(source_root), "CI_ROOT": str(ROOT),
                    "RUNNER_TEMP": str(runner), "CALL_LOG": str(calls_path),
                    "WHEEL_INSTALLED": str(root / "installed"), "FAIL_STAGE": failure, "ROUTE_LANE": lane,
                    "CI_DEPS_READY": "1", "COVERAGE_BASE_SHA": "a" * 40,
                    "HLTHPRT_DB_USER": "postgres", "HLTHPRT_DB_PASSWORD": "synthetic",
                    "HLTHPRT_DB_HOST": "127.0.0.1", "HLTHPRT_DB_PORT": "5432",
                }
                environment_by_name.pop("CI_RUST_BINARIES", None)
                wheel_name = "ptg2_address_canon-0.0.0-cp314-cp314-linux_x86_64.whl"
                if mode == "reuse":
                    prebuilt = root / "prebuilt"
                    prebuilt.mkdir()
                    (prebuilt / wheel_name).write_bytes(b"synthetic prebuilt wheel\n")
                    digest = hashlib.sha256(b"synthetic prebuilt wheel\n").hexdigest()
                    if failure == "digest":
                        digest = "0" * 64
                    (prebuilt / "ptg2-address-canon-wheel.sha256").write_text(f"{digest}  {wheel_name}\n")
                    environment_by_name["CI_RUST_BINARIES"] = str(prebuilt)
                run_result = bash_script(input=CHECK_FUNCTIONS + _directory_wheel_script(),
                    env=environment_by_name, capture_output=True, text=True, timeout=30,
                )
                expected = 1 if failure == "digest" else 17 if failure else 0
                self.assertEqual(run_result.returncode, expected, run_result.stderr)
                phases = re.findall(r"CI_PHASE start name=([a-z-]+)", run_result.stdout)
                expected_phases = ["postgres-prepare", "rust-wheel-build" if mode == "build" else "rust-wheel-reuse"]
                if failure not in ("build", "digest"):
                    expected_phases.append("rust-wheel-install")
                if not failure:
                    expected_phases.append("postgres-tests")
                self.assertEqual(phases, expected_phases)
                endings = re.findall(r"CI_PHASE end name=([a-z-]+) elapsed_seconds=\d+ exit_code=(\d+)",
                                     run_result.stdout)
                self.assertEqual([name for name, _status in endings], expected_phases)
                self.assertEqual([int(status) for _name, status in endings],
                                 [0] * (len(expected_phases) - 1) + [expected])
                calls = calls_path.read_text().splitlines() if calls_path.exists() else []
                native_path = ("tests/test_mrf_publication_receipt_postgres.py" if lane == "core-services"
                               else "tests/test_provider_directory_insurance_network_identity.py")
                native_runs = [call for call in calls if native_path in call]
                if mode == "build":
                    self.assertEqual(sum(call.startswith("build\t") for call in calls), 1)
                    self.assertTrue(calls[0].startswith("build\t-m maturin build --locked --features python-extension --out "))
                    self.assertNotIn("--release", calls[0])
                    installs = calls[1:]
                else:
                    self.assertFalse(any(call.startswith("build\t") for call in calls))
                    installs = calls
                if failure:
                    self.assertFalse(native_runs)
                    self.assertFalse(any(call.startswith("tests\t") for call in calls))
                    if failure == "digest":
                        self.assertEqual(calls, [])
                        self.assertIn("ptg2-address-canon-wheel.sha256", run_result.stderr + run_result.stdout)
                else:
                    self.assertEqual(len(native_runs), 1)
                    self.assertTrue(installs[0].startswith("uv\t--no-config pip install --python "))
                    self.assertIn(" --no-build --no-deps ", installs[0])
                    if mode == "reuse":
                        self.assertTrue(installs[0].endswith(f"/prebuilt/{wheel_name}"))
                    self.assertTrue(installs[1].startswith("uv\t--no-config pip check --python "))
                    self.assertTrue(installs[2].startswith("tests\t"))
                    self.assertEqual(sum(call.startswith("uv\t--no-config pip install") for call in calls), 1)
                self.assertEqual(list(runner.iterdir()), [])

    def test_cms_directory_routes_present_suites_and_keeps_common_tests_required(self):
        required = (
            "tests/test_provider_directory_entities_postgres.py",
            "tests/test_provider_directory_cms_entities.py",
            "tests/test_provider_directory_cms_payers.py",
            "tests/test_provider_directory_insurance_network_identity.py",
        )
        optional = (
            "tests/test_provider_directory_cms_practitioner_navigation.py",
            "tests/test_cms_npd_admission_postgres.py",
            "tests/test_provider_directory_entity_redirect.py",
        )
        cases = [(present, None, None) for present in ((), *((path,) for path in optional), optional)]
        cases += [((), missing, None) for missing in required]
        cases.append((optional, None, optional[1]))
        for present, missing, failure in cases:
            with self.subTest(present=present, missing=missing, failure=failure), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                source = root / "source"
                (source / "tests").mkdir(parents=True)
                for path in required + present:
                    (source / path).touch()
                if missing:
                    (source / missing).unlink()
                calls_path, lifecycle = root / "calls", root / "lifecycle"
                command = root / "timeout"
                command.write_text('#!/bin/bash\n' + r'''
printf '%s\t%s\t%s\t%s\n' "${HLTHPRT_CMS_NPD_ADMISSION_TEST_ARTIFACT_ROOT:-}" "${DB_SCHEMA-<unset>}" "${HLTHPRT_DB_SCHEMA-<unset>}" "$*" >> "$CALL_LOG"
for test_path in "$@"; do
  if [[ " $CMS_TEST_PATHS " = *" $test_path "* ]]; then
    test -f "$test_path" || exit 4
  fi
  test "$test_path" != "$FAIL_FILE" || exit 17
done
''')
                command.chmod(0o755)
                environment = {**os.environ, "SOURCE_ROOT": str(source), "CI_ROOT": str(ROOT),
                    "RUNNER_TEMP": str(root), "CALL_LOG": str(calls_path), "LIFECYCLE": str(lifecycle),
                    "PATH": str(root) + os.pathsep + os.environ["PATH"],
                    "CMS_TEST_PATHS": " ".join(required + optional), "FAIL_FILE": failure or "",
                    "DB_SCHEMA": "mrf", "HLTHPRT_DB_SCHEMA": "directory_synthetic",
                    "HLTHPRT_DB_USER": "postgres", "HLTHPRT_DB_PASSWORD": "synthetic",
                    "HLTHPRT_DB_HOST": "127.0.0.1", "HLTHPRT_DB_PORT": "5432"}
                script = CHECK_FUNCTIONS + r'''
install_address_canon_wheel() { :; }
create_test_database() { printf 'create:%s\n' "$1" >> "$LIFECYCLE"; }
drop_test_database() { printf 'drop:%s\n' "$1" >> "$LIFECYCLE"; }
run_provider_directory_postgres postgresql://synthetic/test directory-source
run_provider_directory_postgres postgresql://synthetic/test directory-source-2
run_provider_directory_postgres postgresql://synthetic/test registry-19
'''
                result = bash_script(input=script, env=environment, capture_output=True, text=True)
                expected = 4 if missing else 17 if failure else 0
                self.assertEqual(result.returncode, expected, result.stderr)
                calls = [line.split("\t", 3) for line in calls_path.read_text().splitlines()]
                arguments = [call.split() for _, _, _, call in calls]
                if missing:
                    self.assertIn(missing, arguments[-1])
                elif not failure:
                    for path in required:
                        self.assertEqual(sum(call.count(path) for call in arguments), 1)
                    for path in optional:
                        self.assertEqual(sum(call.count(path) for call in arguments), int(path in present))
                for call in arguments:
                    self.assertEqual(call[:6], ["--foreground", "420s", "python", "-m", "pytest", "-q"])
                for _, schema_alias, runtime_schema, call in calls:
                    owned = any(path in call.split() for path in required + optional[:2])
                    self.assertEqual(schema_alias, "<unset>" if owned else "mrf")
                    self.assertEqual(runtime_schema, "directory_synthetic")
                admission_roots = [artifact for artifact, _, _, call in calls if optional[1] in call.split()]
                for artifact in admission_roots:
                    self.assertTrue(artifact)
                    self.assertFalse(Path(artifact).exists())
                events = lifecycle.read_text().splitlines()
                self.assertEqual(
                    [event.removeprefix("create:") for event in events if event.startswith("create:")],
                    [event.removeprefix("drop:") for event in events if event.startswith("drop:")],
                )
                self.assertEqual(set(root.iterdir()), {source, command, calls_path, lifecycle})

    def test_directory_source_shards_preserve_all_invocations_and_fixture_inputs(self):
        body = CHECK_FUNCTIONS.split("run_provider_directory_postgres() {", 1)[1].split("  local common_env=(", 1)[0]
        available_paths = set(re.findall(r"tests/[a-z0-9_]+\.py", body))
        calls_by_lane = {}
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "source"
            (source / "tests").mkdir(parents=True)
            for relative in available_paths:
                (source / relative).touch()
            for lane in ("directory-source", "registry-27", "registry-2", "registry-19", "directory-source-2",
                         "registry-12", "registry-10", "all"):
                call_log = Path(temporary) / lane
                script = CHECK_FUNCTIONS + "\nrun_source_routes() {" + body + "}\n" + r'''
log_call() {
  test "$COVERAGE_FILE" = '.coverage.postgres.synthetic'
  test "$PYTEST_ADDOPTS" = '--cov-append --cov-branch --cov-report='
  printf '%s\0' "${HLTHPRT_TIN_NPI_CONNECTOR_POSTGRES_DSN-}" \
    "${HLTHPRT_FHIR_FORMULARY_MIGRATION_POSTGRES_DSN-}" "$@" >> "$CALL_LOG"
  printf '\n' >> "$CALL_LOG"
}
timeout() { log_call timeout "$@"; }
run_owned_provider_directory_postgres() { log_call owned "$@"; }
run_available_cms_postgres() { log_call cms "$@"; }
run_source_routes postgresql://synthetic/test "$ROUTE_LANE"
'''
                result = bash_script(input=script, cwd=source, capture_output=True, text=True,
                    env={**os.environ, "SOURCE_ROOT": str(source), "CI_ROOT": str(ROOT),
                         "CALL_LOG": str(call_log), "ROUTE_LANE": lane,
                         "COVERAGE_FILE": ".coverage.postgres.synthetic",
                         "PYTEST_ADDOPTS": "--cov-append --cov-branch --cov-report="},
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                calls_by_lane[lane] = [line.rstrip("\0").split("\0") for line in call_log.read_text().splitlines()]
        first, second = (calls_by_lane[lane] for lane in ("directory-source", "directory-source-2"))
        admission, candidates, rooted_graph = (calls_by_lane[lane] for lane in ("registry-19", "registry-12", "registry-10"))
        retirement = calls_by_lane["registry-27"] + calls_by_lane["registry-2"]
        self.assertEqual((len(first), len(second), len(retirement)), (3, 4, 2))
        self.assertEqual([len(admission), len(candidates), len(rooted_graph)], [1, 1, 1])
        shards = first[:1] + retirement + first[1:] + admission + candidates + second[:2] + rooted_graph + second[2:]
        self.assertEqual(len(first[0][9:]), 18)
        retirement_tests = [
            "tests/test_provider_directory_terminal_root_retirement_postgres.py",
            "tests/test_provider_directory_terminal_root_retirement_repair_postgres.py",
            "tests/test_provider_directory_terminal_root_retirement_v2_postgres.py",
            "tests/test_provider_directory_terminal_root_retirement_v2_topology_postgres.py",
        ]
        for shard, call in enumerate(retirement):
            self.assertEqual(call[9:15], [
                "-p", "scripts.ci.shard_pytest_nodeids", "--ci-shard-count", "2", "--ci-shard-index", str(shard),
            ])
            self.assertEqual(call[15:], retirement_tests)
        for call in first[:1] + retirement:
            self.assertEqual(call[:2], ["postgresql://synthetic/test", ""])
        self.assertEqual(shards, calls_by_lane["all"])
        selectors = [argument for call in shards for argument in call if argument.startswith("tests/")]
        self.assertEqual(set(selectors), available_paths)
        for path in available_paths:
            self.assertEqual(selectors.count(path), 2 if path in retirement_tests else 1)
        self.assertEqual(second[-2][9:], list(PROVIDER_CANDIDATE_TESTS[:6]))
        self.assertEqual(second[-1][9:], list(PROVIDER_CANDIDATE_TESTS[6:]))
        for call in second[-2:]:
            self.assertEqual(call[:2], ["", "postgresql://synthetic/test"])
        for call in shards:
            if call[2] == "timeout":
                self.assertEqual(call[3:9], ["--foreground", "420s", "python", "-m", "pytest", "-q"])

    def test_directory_source_cohorts_fail_before_later_invocations(self):
        with tempfile.TemporaryDirectory() as temporary:
            for failed_batch, conditional in ((1, False), (2, False), (3, False), (2, True), (3, True)):
                with self.subTest(failed_batch=failed_batch, conditional=conditional):
                    call_log = Path(temporary) / f"{failed_batch}-{conditional}"
                    script = CHECK_FUNCTIONS + r'''
invocation=0
timeout() {
  invocation=$((invocation + 1))
  printf '%s\t%s\n' "$HLTHPRT_TIN_NPI_CONNECTOR_POSTGRES_DSN" "$*" >> "$CALL_LOG"
  if [ "$invocation" = "$FAILED_BATCH" ]; then return 17; fi
}
run_owned_provider_directory_postgres() { return 99; }
'''
                    invoke = "run_provider_directory_postgres postgresql://synthetic/test all"
                    script += (f'if {invoke}; then exit 99; else exit "$?"; fi\n'
                               if conditional else invoke + "\n")
                    result = bash_script(input=script, capture_output=True, text=True,
                        env={**os.environ, "SOURCE_ROOT": temporary, "CI_ROOT": str(ROOT),
                             "CALL_LOG": str(call_log), "FAILED_BATCH": str(failed_batch)},
                    )
                    self.assertEqual(result.returncode, 17, result.stderr)
                    calls = call_log.read_text().splitlines()
                    self.assertEqual(len(calls), failed_batch)
                    for call in calls:
                        self.assertTrue(call.startswith(
                            "postgresql://synthetic/test\t--foreground 420s python -m pytest -q "))

    def test_provider_candidate_batches_keep_optional_modules_and_failures(self):
        body = "  local provider_candidate_tests=()" + CHECK_FUNCTIONS.split(
            "  local provider_candidate_tests=()", 1
        )[1].split("\n  fi\n\n  local common_env=", 1)[0]
        variants = [(), PROVIDER_CANDIDATE_TESTS, PROVIDER_CANDIDATE_TESTS[:6],
                    PROVIDER_CANDIDATE_TESTS[6:], PROVIDER_CANDIDATE_TESTS[::2]]
        cases = [(present, 0) for present in variants] + [(PROVIDER_CANDIDATE_TESTS, failed) for failed in (1, 2)]
        for present, failed in cases:
            with self.subTest(present=present, failed=failed), tempfile.TemporaryDirectory() as temporary:
                source = Path(temporary) / "source"
                (source / "tests").mkdir(parents=True)
                for path in present:
                    (source / path).touch()
                call_log = Path(temporary) / "calls"
                script = CHECK_FUNCTIONS + "\nrun_candidates() { local dsn=$1\n" + body + "\n}\n" + r'''
calls=0
timeout() {
  calls=$((calls + 1))
  printf '%s\t%s\t%s\t%s\n' "$HLTHPRT_FHIR_FORMULARY_MIGRATION_POSTGRES_DSN" \
    "$COVERAGE_FILE" "$PYTEST_ADDOPTS" "$*" >> "$CALL_LOG"
  [ "$calls" -ne "$FAIL_CALL" ] || return 17
}
run_candidates postgresql://synthetic/test
'''
                environment = {**os.environ, "SOURCE_ROOT": str(source), "CI_ROOT": str(ROOT),
                               "CALL_LOG": str(call_log), "FAIL_CALL": str(failed),
                               "COVERAGE_FILE": ".coverage.postgres.directory-source-2",
                               "PYTEST_ADDOPTS": "--cov=process --cov-branch --cov-append --cov-report="}
                result = bash_script(input=script, env=environment,
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, 17 if failed else 0, result.stderr)
                calls = [line.split("\t", 3) for line in call_log.read_text().splitlines()] if call_log.exists() else []
                batches = [present[offset:offset + 6] for offset in range(0, len(present), 6)]
                if failed:
                    batches = batches[:failed]
                self.assertEqual(len(calls), len(batches))
                for call, batch in zip(calls, batches):
                    self.assertEqual(call[:3], ["postgresql://synthetic/test", environment["COVERAGE_FILE"],
                                               environment["PYTEST_ADDOPTS"]])
                    self.assertEqual(shlex.split(call[3]),
                                     ["--foreground", "420s", "python", "-m", "pytest", "-q", *batch])

    def test_reference_family_cohorts_preserve_limits_inputs_and_failure_cleanup(self):
        body = "  local geo_reference_test\n" + CHECK_FUNCTIONS.split(
            "  local geo_reference_test\n", 1
        )[1].split('\n  if [ -f "$repository_root/tests/test_entity_address_result_generation_postgres.py" ]; then', 1)[0]
        archive = "tests/test_reference_family_archive_postgres.py"
        publication = "tests/test_mrf_publication_receipt_postgres.py"
        geo = "tests/test_geo_reference_family_postgres.py"
        places = "tests/test_places_zcta_cancel_postgres.py"
        all_paths = (archive, geo, publication, places)
        cases = [(present, "", "", 0) for present in ((), (archive,), (publication,), all_paths)]
        cases.append((all_paths, geo, "", 0))
        cases.extend((all_paths, geo, stage, cohort) for stage in ("pytest", "drop") for cohort in (1, 2))
        for present, dedicated_geo, failure, failed_cohort in cases:
            with self.subTest(present=present, geo=dedicated_geo, failure=failure, cohort=failed_cohort), \
                    tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                source = root / "source"
                (source / "tests").mkdir(parents=True)
                for path in present:
                    (source / path).touch()
                call_log = root / "calls"
                script = CHECK_FUNCTIONS + "\nrun_reference_cases() { local dsn=$1 test_path\n" + body + "\n}\n" + r'''
cohort=0
geo_reference_native_test_path() { printf '%s' "$DEDICATED_GEO"; }
run_geo_reference_postgres() { printf 'geo\t%s\n' "$@" >> "$CALL_LOG"; }
create_test_database() {
  cohort=$((cohort + 1))
  printf 'create\t%s\n' "$1" >> "$CALL_LOG"
}
drop_test_database() {
  printf 'drop\t%s\n' "$1" >> "$CALL_LOG"
  [ "$FAIL_STAGE:$FAIL_COHORT" != "drop:$cohort" ] || return 19
}
timeout() {
  printf 'test\t%s\t%s\t%s\t%s\n' "$HLTHPRT_REFERENCE_FAMILY_ARCHIVE_TEST_DSN" \
    "$COVERAGE_FILE" "$PYTEST_ADDOPTS" "$*" >> "$CALL_LOG"
  [ "$FAIL_STAGE:$FAIL_COHORT" != "pytest:$cohort" ] || return 17
}
run_reference_cases postgresql://synthetic/test
'''
                environment = {**os.environ, "SOURCE_ROOT": str(source), "CI_ROOT": str(ROOT),
                               "CALL_LOG": str(call_log), "DEDICATED_GEO": dedicated_geo,
                               "FAIL_STAGE": failure, "FAIL_COHORT": str(failed_cohort),
                               "COVERAGE_FILE": ".coverage.postgres.synthetic",
                               "PYTEST_ADDOPTS": "--cov=process --cov-branch --cov-append --cov-report="}
                result = bash_script(input=script, env=environment,
                                        capture_output=True, text=True, timeout=10)
                self.assertEqual(result.returncode, 1 if failure == "pytest" else 19 if failure else 0,
                                 result.stderr)
                calls = [line.split("\t") for line in call_log.read_text().splitlines()] if call_log.exists() else []
                batches = [[path for path in present if path not in (publication, dedicated_geo)],
                           [publication] if publication in present else []]
                batches = [batch for batch in batches if batch]
                if failure:
                    batches = batches[:failed_cohort]
                executions = [call for call in calls if call[0] == "test"]
                self.assertEqual(len(executions), len(batches))
                databases = []
                for execution, batch in zip(executions, batches):
                    self.assertRegex(execution[1], r"^postgresql://synthetic/hc_reference_family_[0-9a-f]{32}$")
                    database = execution[1].rsplit("/", 1)[1]
                    databases.append(database)
                    self.assertEqual(execution[2:4], [environment["COVERAGE_FILE"], environment["PYTEST_ADDOPTS"]])
                    self.assertEqual(shlex.split(execution[4]),
                                     ["--foreground", "420s", "python", "-m", "pytest", "-q", *batch])
                    self.assertLess(calls.index(["create", database]), calls.index(execution))
                    self.assertGreater(calls.index(["drop", database]), calls.index(execution))
                self.assertEqual(len(databases), len(set(databases)))
                self.assertEqual([call[1] for call in calls if call[0] == "create"], databases)
                self.assertEqual([call[1] for call in calls if call[0] == "drop"], databases)
                self.assertEqual([call[1] for call in calls if call[0] == "geo"],
                                 [dedicated_geo] if dedicated_geo and not failure else [])

    def test_services_primary_shards_keep_the_same_corpus_and_single_optional_routes(self):
        core_body = CHECK_FUNCTIONS.split("run_core_postgres() {", 1)[1].split("\nrun_postgres() {", 1)[0]
        available_paths = set(re.findall(r"tests/[a-z0-9_]+\.py", core_body))
        calls_by_lane = {}
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "source"
            (source / "tests").mkdir(parents=True)
            for relative in available_paths:
                (source / relative).touch()
            for lane in ("core-services", "core-services-2", "registry-31"):
                call_log = Path(temporary) / lane
                script = CHECK_FUNCTIONS + r'''
log_call() { printf '%s\0' "$@" >> "$CALL_LOG"; printf '\n' >> "$CALL_LOG"; }
timeout() { log_call "$@"; }
run_scoped_archive_postgres() { log_call archive "$@"; }
geo_reference_native_test_path() { printf '%s\n' tests/test_geo_reference_family_postgres.py; }
run_geo_reference_postgres() { log_call "$@"; }
run_plan_release_postgres() { log_call plan-release; }
create_test_database() { :; }
drop_test_database() { :; }
python3() { printf '%s\n' synthetic; }
run_core_postgres postgresql://postgres:postgres@localhost:5432/test "$ROUTE_LANE"
'''
                result = bash_script(input=script, cwd=source, capture_output=True, text=True,
                    env={**os.environ, "SOURCE_ROOT": str(source), "CI_ROOT": str(ROOT),
                         "HLTHPRT_DB_USER": "postgres", "HLTHPRT_DB_PASSWORD": "postgres",
                         "CALL_LOG": str(call_log), "ROUTE_LANE": lane},
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                calls_by_lane[lane] = [line.rstrip("\0").split("\0") for line in call_log.read_text().splitlines()]
        first, second = (calls_by_lane[lane][0] for lane in ("core-services", "core-services-2"))
        prefix = ["--foreground", "420s", "python", "-m", "pytest", "-q", "-p",
                  "scripts.ci.shard_pytest_nodeids", "--ci-shard-count", "2", "--ci-shard-index"]
        self.assertEqual(first[:11], prefix)
        self.assertEqual(second[:11], prefix)
        self.assertEqual(first[11], "0")
        self.assertEqual(second[11], "1")
        self.assertEqual(first[12:], second[12:])
        self.assertEqual(len(first[12:]), 51)
        self.assertEqual(len(set(first[12:])), 51)
        self.assertEqual(calls_by_lane["core-services-2"][1:], [["plan-release"]])
        self.assertNotIn(["plan-release"], calls_by_lane["core-services"])
        self.assertEqual(len(calls_by_lane["registry-31"]), 1)
        optional_paths = [argument for call in calls_by_lane["core-services"][1:] + calls_by_lane["registry-31"]
                          for argument in call if argument.startswith("tests/")]
        self.assertEqual(len(optional_paths), 27)
        self.assertEqual(len(set(optional_paths)), 27)
        self.assertEqual(optional_paths.count("tests/test_geo_reference_family_postgres.py"), 1)

    def test_available_archive_suites_route_into_database_lane(self):
        names = (
            "test_code_sets_result_archive_postgres.py",
            "test_code_sets_publication_postgres.py",
            "test_ms_drg_result_generation_postgres.py",
        )
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "source"
            tests = source / "tests"
            tests.mkdir(parents=True)
            log = Path(temporary) / "routes"
            script = CHECK_FUNCTIONS + r'''
timeout() { :; }
run_scoped_archive_postgres() { printf '%s\n' "$*" >> "$ROUTE_LOG"; }
run_core_postgres postgresql://postgres:postgres@127.0.0.1:5432/test core-services
'''
            for present in (names, names[:1], names[1:2]):
                for path in tests.iterdir():
                    path.unlink()
                for name in present:
                    (tests / name).touch()
                (source / REQUIRED_IMPORT_NATIVE_TESTS[0]).touch()
                result = bash_script(input=script, cwd=source,
                    env={**os.environ, "SOURCE_ROOT": str(source), "CI_ROOT": str(ROOT),
                         "HLTHPRT_DB_USER": "postgres", "HLTHPRT_DB_PASSWORD": "postgres",
                         "ROUTE_LOG": str(log)},
                    capture_output=True, text=True,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                calls = log.read_text().splitlines()
                self.assertEqual(len(calls), 2 if len(present) == 3 else 1)
                self.assertFalse(any(call.endswith(REQUIRED_IMPORT_NATIVE_TESTS[0]) for call in calls))
                for name in present:
                    self.assertTrue(any(name in call for call in calls), name)
                for name in names:
                    if name not in present:
                        self.assertFalse(any(name in call for call in calls), name)
                log.unlink()

    def test_guarded_database_creation_stops_after_initial_drop_failure(self):
        with tempfile.TemporaryDirectory() as temporary:
            log = Path(temporary) / "calls"
            script = CHECK_FUNCTIONS + r'''
drop_test_database() { printf 'drop %s\n' "$1" >> "$CALL_LOG"; return 13; }
createdb() { printf 'unexpected create\n' >> "$CALL_LOG"; }
create_test_database hc_custom_import_test_0123456789abcdef0123456789abcdef || exit "$?"
'''
            result = bash_script(input=script, capture_output=True, text=True, timeout=5,
                env={**os.environ, "SOURCE_ROOT": temporary, "CI_ROOT": str(ROOT), "CALL_LOG": str(log)},
                check=False,
            )
            self.assertEqual(result.returncode, 13, result.stderr)
            self.assertEqual(log.read_text().splitlines(),
                             ["drop hc_custom_import_test_0123456789abcdef0123456789abcdef"])

    def test_scoped_archive_uses_disposable_port_and_cleans_exact_database(self):
        workflow = yaml.safe_load((ROOT / ".github/workflows/healthcare.yml").read_text())
        postgres = workflow["jobs"]["address-canonical-db-tests"]["services"]["postgres"]
        self.assertIn("5440:5432", postgres["ports"])
        with tempfile.TemporaryDirectory() as temporary:
            log = Path(temporary) / "archive.log"
            script = CHECK_FUNCTIONS + r'''
DROP_CALL_COUNT=0
dropdb() {
  DROP_CALL_COUNT=$((DROP_CALL_COUNT + 1))
  printf 'drop %s\n' "$*" >> "$ARCHIVE_LOG"
  if [ "$DROP_CALL_COUNT" -eq 2 ]; then
    test "$PGDATABASE" = postgres
    return "$DROP_STATUS"
  fi
}
createdb() { printf 'create %s\n' "$*" >> "$ARCHIVE_LOG"; }
psql() { printf 'extension %s\n' "$*" >> "$ARCHIVE_LOG"; }
timeout() {
  test "$PGHOST:$PGPORT:$PGUSER:$PGDATABASE" = \
    "127.0.0.1:5440:postgres:hc_florida_projection_0123456789abcdef0123456789abcdef"
  test "$HLTHPRT_DB_DATABASE:$HLTHPRT_DB_DATABASE_OVERRIDE" = \
    "hc_florida_projection_0123456789abcdef0123456789abcdef:hc_florida_projection_0123456789abcdef0123456789abcdef"
  test "$PGPASSWORD" = postgres
  printf 'run %s\n' "$FLORIDA_SNAPSHOT_TEST_DATABASE_URL" >> "$ARCHIVE_LOG"
  return "$TEST_STATUS"
}
run_scoped_archive_postgres hc_florida_projection_0123456789abcdef0123456789abcdef \
  FLORIDA_SNAPSHOT_TEST_DATABASE_URL postgresql+asyncpg://postgres@127.0.0.1:5440 \
  tests/test_florida_projection_archive_postgres.py || exit "$?"
test -z "${FLORIDA_SNAPSHOT_TEST_DATABASE_URL:-}"
test "$PGDATABASE" = sentinel
test "$HLTHPRT_DB_DATABASE:$HLTHPRT_DB_DATABASE_OVERRIDE" = sentinel:sentinel
'''
            for status, drop_status, expected in ((0, 0, 0), (17, 0, 17), (0, 7, 1)):
                result = bash_script(input=script,
                    env={**os.environ, "SOURCE_ROOT": temporary, "CI_ROOT": str(ROOT),
                         "ARCHIVE_LOG": str(log), "TEST_STATUS": str(status),
                         "DROP_STATUS": str(drop_status), "HLTHPRT_DB_HOST": "localhost",
                         "HLTHPRT_DB_PORT": "5432", "HLTHPRT_DB_USER": "postgres",
                         "HLTHPRT_DB_PASSWORD": "postgres", "PGDATABASE": "sentinel",
                         "HLTHPRT_DB_DATABASE": "sentinel",
                         "HLTHPRT_DB_DATABASE_OVERRIDE": "sentinel"},
                    capture_output=True, text=True,
                )
                self.assertEqual(result.returncode, expected, result.stderr)
                self.assertEqual(log.read_text().splitlines(), [
                    "drop --if-exists --host 127.0.0.1 --port 5440 --username postgres "
                    "hc_florida_projection_0123456789abcdef0123456789abcdef",
                    "create --host 127.0.0.1 --port 5440 --username postgres "
                    "hc_florida_projection_0123456789abcdef0123456789abcdef",
                    "extension --no-psqlrc --set=ON_ERROR_STOP=1 --command "
                    "CREATE EXTENSION IF NOT EXISTS intarray WITH SCHEMA public --command "
                    "CREATE EXTENSION IF NOT EXISTS btree_gin WITH SCHEMA public --command "
                    "CREATE EXTENSION IF NOT EXISTS postgis WITH SCHEMA public",
                    "run postgresql+asyncpg://postgres@127.0.0.1:5440/"
                    "hc_florida_projection_0123456789abcdef0123456789abcdef",
                    "drop --if-exists --host 127.0.0.1 --port 5440 --username postgres "
                    "hc_florida_projection_0123456789abcdef0123456789abcdef",
                ])
                log.unlink()

    def test_installed_archive_cleanup_requires_process_drain_receipt(self):
        with tempfile.TemporaryDirectory() as temporary:
            log = Path(temporary) / "calls"
            script = CHECK_FUNCTIONS + r'''
dropdb() { printf 'drop %s\n' "$*" >> "$CALL_LOG"; }
createdb() { :; }
psql() { :; }
timeout() { echo 'installed tests must not use foreground timeout' >&2; return 99; }
python() {
  test "$1" = "$CI_ROOT/scripts/healthcare/supervise_installed.py"
  test "$3" = "$TEST_PATH"
  test "$HLTHPRT_CUSTOM_IMPORT_POSTGRES_DSN" = postgresql://postgres@127.0.0.1:5440/hc_custom_import_test_0123456789abcdef0123456789abcdef
  if [[ "$TEST_PATH" = *installed_operator_postgres.py ]]; then
    if [ "$ACQUISITION" = 1 ]; then
      test "$4" = tests/test_custom_import_installed_acquisition_postgres.py
      test "${*:5}" = '-n 2 --dist worksteal --durations=9 -vv'
    else
      test "${*:4}" = '-n 2 --dist worksteal --durations=9 -vv'
    fi
  else
    test "$#" = 3
  fi
  printf 'supervised\n' >> "$CALL_LOG"
  if [ "$DRAINED" = 1 ]; then printf 'drained\n' > "$2"; fi
  return "$TEST_STATUS"
}
set -- "$TEST_PATH"
if [[ "$TEST_PATH" = *installed_operator_postgres.py ]]; then
  if [ "$ACQUISITION" = 1 ]; then
    set -- "$@" tests/test_custom_import_installed_acquisition_postgres.py
  fi
  set -- "$@" -n 2 --dist worksteal --durations=9 -vv
fi
if [ "$BACKGROUND" = 1 ]; then
  run_scoped_archive_postgres_body hc_custom_import_test_0123456789abcdef0123456789abcdef \
    HLTHPRT_CUSTOM_IMPORT_POSTGRES_DSN postgresql://postgres@127.0.0.1:5440 "$@" &
  wait "$!"
else
  run_scoped_archive_postgres hc_custom_import_test_0123456789abcdef0123456789abcdef \
    HLTHPRT_CUSTOM_IMPORT_POSTGRES_DSN postgresql://postgres@127.0.0.1:5440 "$@" || exit "$?"
fi
'''
            paths = ("tests/test_custom_import_installed_operator_postgres.py", *REQUIRED_IMPORT_NATIVE_TESTS[1:])
            cases = [(path, status, drained, 0) for path in paths
                     for status, drained in ((0, 1), (17, 1), (124, 1), (0, 0), (17, 0), (124, 0))]
            cases += [(path, status, 1, 1) for path in paths[1:] for status in (0, 17)]
            cases = [(*case, 0) for case in cases] + [(*case, 1) for case in cases if case[0] == paths[0]]
            for path, status, drained, background, acquisition in cases:
                with self.subTest(path=path, status=status, drained=drained, background=background, acquisition=acquisition):
                    result = bash_script(input=script, capture_output=True, text=True,
                        env={**os.environ, "SOURCE_ROOT": temporary, "CI_ROOT": str(ROOT),
                             "RUNNER_TEMP": temporary, "CALL_LOG": str(log),
                             "HLTHPRT_DB_USER": "postgres", "HLTHPRT_DB_PASSWORD": "postgres",
                             "TEST_STATUS": str(status), "DRAINED": str(drained), "TEST_PATH": path,
                             "BACKGROUND": str(background), "ACQUISITION": str(acquisition)},
                    )
                    self.assertEqual(result.returncode, status or (0 if drained else 1), result.stderr)
                    calls = log.read_text().splitlines()
                    self.assertEqual(calls[1], "supervised")
                    self.assertEqual(sum(call.startswith("drop ") for call in calls), 2 if drained else 1)
                    if not drained:
                        self.assertIn("retained disposable database: hc_custom_import_test_0123456789abcdef0123456789abcdef",
                                      result.stderr)
                    self.assertFalse(list(Path(temporary).glob("healthcare-installed-drain.*")))
                    log.unlink()

    def test_address_archive_routes_only_available_native_suites(self):
        names = (
            "test_entity_address_snapshot_stage_postgres.py",
            "test_entity_address_snapshot_source_postgres.py",
        )
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "source"
            tests = source / "tests"
            tests.mkdir(parents=True)
            log = Path(temporary) / "routes"
            script = CHECK_FUNCTIONS + r'''
env() { :; }
pg_dump() { :; }
pg_restore() { :; }
run_scoped_archive_postgres() {
  printf '%s\t%s\t%s\n' "$HLTHPRT_ENTITY_ADDRESS_ARCHIVE_TEST_PG_DUMP" \
    "$HLTHPRT_ENTITY_ADDRESS_ARCHIVE_TEST_PG_RESTORE" "$*" >> "$ROUTE_LOG"
}
run_provider_directory_postgres postgresql://postgres:postgres@127.0.0.1:5432/test directory-address
'''
            for present in (names, names[:1], ()):
                for path in tests.iterdir():
                    path.unlink()
                for name in present:
                    (tests / name).touch()
                result = bash_script(input=script, cwd=source,
                    env={**os.environ, "SOURCE_ROOT": str(source), "CI_ROOT": str(ROOT),
                         "HLTHPRT_DB_USER": "postgres", "HLTHPRT_DB_PASSWORD": "postgres",
                         "ROUTE_LOG": str(log)},
                    capture_output=True, text=True,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                calls = log.read_text().splitlines() if log.exists() else []
                self.assertEqual(len(calls), 1 if present else 0)
                if present:
                    dump, restore, call = calls[0].split("\t", 2)
                    self.assertEqual((dump, restore), ("pg_dump", "pg_restore"))
                    self.assertRegex(call, r"^hc_entity_address_stage_[0-9a-f]{32} ")
                    self.assertIn("HLTHPRT_ENTITY_ADDRESS_ARCHIVE_TEST_DSN", call)
                    self.assertIn("@127.0.0.1:5440", call)
                    for name in names:
                        self.assertEqual(name in call, name in present)
                    log.unlink()

    def test_core_ptg_routes_guarded_result_archive_proofs(self):
        names = (
            "test_result_archive_adoption_postgres.py",
            "test_result_archive_candidate_preparation_postgres.py",
            "test_result_archive_closure_postgres.py",
            "test_registry_ptg_cohort_authority_postgres.py",
            "test_result_archive_candidate_initialization_postgres.py",
            "test_result_archive_candidate_validation_postgres.py",
        )
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "source"
            tests = source / "tests"
            tests.mkdir(parents=True)
            for name in names:
                (tests / name).touch()
            for path in REQUIRED_IMPORT_NATIVE_TESTS[1:]:
                (source / path).touch()
            log = Path(temporary) / "routes"
            script = CHECK_FUNCTIONS + r'''
run_scoped_archive_postgres() { :; }
run_scoped_archive_postgres_body() { run_scoped_archive_postgres "$@"; }
timeout() {
  if [[ "$*" = *test_result_archive_* ]]; then
    printf '%s\t%s\t%s\t%s\n' "$HLTHPRT_PTG2_V4_MAP_POSTGRES_TEST" \
      "$HLTHPRT_PTG2_V4_MIGRATION_POSTGRES_DSN" \
      "$HLTHPRT_PTG2_ARCHIVE_CANDIDATE_POSTGRES_TEST" "$*" >> "$ROUTE_LOG"
  fi
}
run_core_postgres postgresql://postgres:postgres@127.0.0.1:5432/test core-ptg
'''
            result = bash_script(input=script, cwd=source,
                env={**os.environ, "SOURCE_ROOT": str(source), "CI_ROOT": str(ROOT),
                     "HLTHPRT_DB_USER": "postgres", "HLTHPRT_DB_PASSWORD": "postgres",
                     "ROUTE_LOG": str(log), "HLTHPRT_PTG2_V4_MAP_POSTGRES_TEST": "",
                     "HLTHPRT_PTG2_V4_MIGRATION_POSTGRES_DSN": "",
                     "HLTHPRT_PTG2_ARCHIVE_CANDIDATE_POSTGRES_TEST": ""},
                capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            calls = [line.split("\t", 3) for line in log.read_text().splitlines()]
            self.assertEqual(len(calls), 2)
            self.assertEqual(calls[0][:2], ["1", "postgresql://postgres:postgres@127.0.0.1:5432/test"])
            self.assertEqual(calls[1][2], "1")
            for name in names[:4]:
                self.assertIn(name, calls[0][3])
            for name in names[4:]:
                self.assertIn(name, calls[1][3])

    def test_registry_native_wheel_probe_refuses_source_shims_and_unverified_records(self):
        probe = CHECK_FUNCTIONS.split("verify_registry_native_wheel() {\n  python -I - \"$1\" \"$2\" <<'PY'\n", 1)[1].split("\nPY\n}", 1)[0]
        for stage in ("source-shadow", "python-shim", "missing-record", "changed-record", "pure-wheel"):
            with self.subTest(stage=stage), tempfile.TemporaryDirectory() as temporary:
                source = Path(temporary)
                exports = (*REGISTRY_PTG_GRAPH_EXPORTS, "encode_registry_ptg_capture_batch", "custom_import_graph_projection_columns_v1",
                           "custom_import_source_columns_v1", "custom_import_graph_document_fragments_v1")
                module, info = _native_wheel_fixture(source, "\n".join(f"{name} = len" for name in exports))
                if stage == "pure-wheel":
                    (info / "WHEEL").write_text("Wheel-Version: 1.0\nRoot-Is-Purelib: true\n")
                elif stage == "missing-record":
                    (info / "RECORD").write_text("")
                elif stage == "changed-record":
                    module.write_text(module.read_text() + "\n# changed after installation\n")
                environment = {**os.environ, "PYTHONPATH": str(source), "PYTHONDONTWRITEBYTECODE": "1"}
                checkout = source if stage == "source-shadow" else source / "checkout"
                checkout.mkdir(exist_ok=True)
                for office in ("0", "1", "graph-projection", "source-preparation", "graph-fragments", "naic", "publication-worker", "manual-location-commands", "catalog-observation"):
                    prefix = "" if stage == "source-shadow" else "import sys; sys.path.insert(0, sys.argv[3])\n"
                    result = subprocess.run([sys.executable, "-I", "-S", "-", str(checkout), office, str(source)],
                                            input=prefix + probe, cwd=source, env=environment,
                                            capture_output=True, text=True, timeout=30)
                    self.assertNotEqual(result.returncode, 0, result.stderr)
                    expected = {"source-shadow": "Source checkout shadows native registry wheel", "python-shim": "no loaded compiled module",
                                "missing-record": "outside its installed wheel", "changed-record": "wheel content changed",
                                "pure-wheel": "wheel metadata is missing"}[stage]
                    self.assertIn(expected, result.stderr)

    def test_native_wheel_probe_requires_only_the_closed_mode_exports(self):
        probe = CHECK_FUNCTIONS.split("verify_registry_native_wheel() {\n  python -I - \"$1\" \"$2\" <<'PY'\n", 1)[1].split("\nPY\n}", 1)[0]
        capture = "encode_registry_ptg_capture_batch"
        projection = "custom_import_graph_projection_columns_v1"
        source_columns = "custom_import_source_columns_v1"
        fragments = "custom_import_graph_document_fragments_v1"
        naic = "encode_naic_company_registry_observations"
        worker = "partition_network_membership_commands"
        observation = "encode_catalog_observation_page"
        modes = {"0": REGISTRY_PTG_GRAPH_EXPORTS, "1": (*REGISTRY_PTG_GRAPH_EXPORTS, capture),
                 "graph-projection": (projection,), "source-preparation": (source_columns,),
                 "graph-fragments": (fragments,), "naic": (naic,), "publication-worker": (worker,),
                 "manual-location-commands": ("canonicalize_batch", "canon_version"),
                 "catalog-observation": (observation,)}
        exports = (*REGISTRY_PTG_GRAPH_EXPORTS, capture, projection, source_columns, fragments, naic, worker,
                   "canonicalize_batch", "canon_version", observation)
        for missing in (None, *exports):
            with self.subTest(missing=missing), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                source, wheel = root / "source", root / "wheel"
                source.mkdir()
                module_source = "\n".join(
                    f"compiled_fixture.{name} = {name} = compiled_function" for name in exports if name != missing)
                module_source += "\n" + SOURCE_BOUNDS_SIGNATURE_FIXTURE
                _native_wheel_fixture(wheel, module_source, compiled=True)
                for mode in (*modes, "unknown"):
                    result = subprocess.run([sys.executable, "-I", "-S", "-", str(source), mode, str(wheel)],
                                            input="import sys; sys.path.insert(0, sys.argv[3])\n" + probe,
                                            cwd=source, capture_output=True, text=True, timeout=30)
                    self.assertEqual(result.returncode == 0, mode in modes and missing not in modes[mode], result.stderr)
                    if mode not in modes:
                        self.assertIn("Unknown native wheel capability", result.stderr)
                    elif missing in modes[mode]:
                        self.assertIn("Native registry extension is incomplete", result.stderr)

    def test_registry_native_probe_refuses_conventional_pytest_source_shadows_without_importing(self):
        probe = CHECK_FUNCTIONS.split("verify_registry_native_wheel() {\n  python -I - \"$1\" \"$2\" <<'PY'\n", 1)[1].split("\nPY\n}", 1)[0]
        shadow_check = probe.split("\nimport ptg2_address_canon as native", 1)[0]
        for kind in ("module", "package", "bytecode", "extension", "symlink", "test-module", "test-package", "absent"):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as temporary:
                source = Path(temporary) / "source"
                source.mkdir()
                directory = source / "tests" if kind.startswith("test-") else source
                directory.mkdir(exist_ok=True)
                body = "raise AssertionError('source shadow must not execute')\n"
                if kind in ("module", "test-module"):
                    (directory / "ptg2_address_canon.py").write_text(body)
                elif kind in ("package", "test-package"):
                    package = directory / "ptg2_address_canon"
                    package.mkdir()
                    (package / "__init__.py").write_text(body)
                elif kind == "bytecode":
                    original = Path(temporary) / "original.py"
                    original.write_text(body)
                    py_compile.compile(str(original), cfile=str(directory / "ptg2_address_canon.pyc"), doraise=True)
                elif kind == "extension":
                    from importlib.machinery import EXTENSION_SUFFIXES
                    (directory / ("ptg2_address_canon" + EXTENSION_SUFFIXES[0])).touch()
                elif kind == "symlink":
                    original = Path(temporary) / "original.py"
                    original.write_text(body)
                    (directory / "ptg2_address_canon.py").symlink_to(original)
                for office in ("0", "1", "graph-projection", "source-preparation", "graph-fragments", "naic"):
                    result = subprocess.run([sys.executable, "-I", "-S", "-", str(source), office], input=shadow_check,
                                            cwd=source, capture_output=True, text=True, timeout=30)
                    self.assertEqual(result.returncode == 0, kind == "absent", result.stderr)
                    if kind != "absent":
                        self.assertIn("Source checkout shadows native registry wheel", result.stderr)
                        self.assertNotIn("source shadow must not execute", result.stderr)

    def test_registry_scope_native_route_is_source_bound_and_bootstrap_failures_stop_imports(self):
        cases = [(None, "", "core-ptg", 0), (None, "", "core-services", 0)]
        cases += [(path, "", "core-ptg", 1) for path in REGISTRY_PTG_SCOPE_CAPABILITY]
        cases += [(None, stage, "core-ptg", status) for stage, status in (
            ("identity", 1), ("dirty", 17), ("staged", 17), ("untracked", 17),
            ("build", 17), ("install", 17), ("exports", 29), ("tests", 31), ("symlink", 1),
        )]
        cases += [(None, name + ":non-builtin", "core-ptg", 1) for name in REGISTRY_PTG_GRAPH_EXPORTS]
        cases = [(missing, failure, lane, expected, False) for missing, failure, lane, expected in cases]
        cases += [(None, "", "core-ptg", 0, True), (None, "", "core-services", 0, True)]
        cases += [(None, stage, "core-ptg", status, True) for stage, status in (
            ("witness", 0), ("missing-witness-report", 1), ("witness-symlink", 1), ("dangling-witness", 1),
        )]
        cases += [(path, "", "core-ptg", 1, True) for path in REGISTRY_PTG_OFFICE_CAPABILITY]
        cases += [("only:" + path, "", "core-ptg", 1, True) for path in REGISTRY_PTG_OFFICE_SOURCES]
        cases += [(None, stage, "core-ptg", 1, True) for stage in (
            "empty-report", "invalid-report", "large-report", "no-tests", "bad-count", "summary-skipped",
            "skipped", "error", "failure", "missing-office-report", "report-cleanup",
            *REGISTRY_PTG_GRAPH_EXPORTS, "encode_registry_ptg_capture_batch",
            *(name + ":non-builtin" for name in (*REGISTRY_PTG_GRAPH_EXPORTS, "encode_registry_ptg_capture_batch")),
            "encode_registry_ptg_capture_batch:not-callable", "symlink", "dangling-office", "identity",
        )]
        cases += [(None, stage, "core-ptg", status, True) for stage, status in (
            ("build", 17), ("install", 17), ("tests", 31), ("dirty", 17), ("staged", 17), ("untracked", 17),
        )]
        for missing, failure, lane, expected, office in cases:
            with self.subTest(missing=missing, failure=failure, lane=lane, office=office), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                source, runner = root / "source", root / "runner"
                runner.mkdir()
                witness = failure in {"witness", "missing-witness-report", "witness-symlink", "dangling-witness"}
                capability = (*REGISTRY_PTG_SCOPE_CAPABILITY, *(REGISTRY_PTG_OFFICE_CAPABILITY if office else ()),
                              *((REGISTRY_PTG_OFFICE_WITNESS_TEST,) if witness else ()))
                only = missing.removeprefix("only:") if missing and missing.startswith("only:") else None
                for relative in capability:
                    path = source / relative
                    path.parent.mkdir(parents=True, exist_ok=True)
                    if not only or relative == only:
                        path.write_text("# synthetic source\n")
                exports = (*REGISTRY_PTG_GRAPH_EXPORTS, "encode_registry_ptg_capture_batch") if office else REGISTRY_PTG_GRAPH_EXPORTS
                (source / "ptg2_address_canon.py").write_text("\n".join(
                    f"{name} = 0" if failure == name + ":not-callable" else
                    f"def {name}(): pass" if failure == name + ":non-builtin" else
                    f"{name} = len  # synthetic builtin placeholder"
                    for name in exports if name != failure
                ))
                for relative in REQUIRED_IMPORT_NATIVE_TESTS:
                    (source / relative).touch()
                if missing and not only:
                    (source / missing).unlink()
                if failure in {"symlink", "dangling-office", "witness-symlink", "dangling-witness"}:
                    path = source / (REGISTRY_PTG_OFFICE_WITNESS_TEST if witness else
                                     REGISTRY_PTG_OFFICE_SOURCES[0] if office else REGISTRY_PTG_SCOPE_TESTS[0])
                    path.unlink()
                    path.symlink_to(source / ("missing-office.py" if failure in {"dangling-office", "dangling-witness"}
                                              else REGISTRY_PTG_SCOPE_TESTS[1]))
                calls = root / "calls"
                calls.touch()
                environment = {
                    **os.environ, "SOURCE_ROOT": str(source), "CI_ROOT": str(ROOT),
                    "SOURCE_SHA": "a" * 40, "RUNNER_TEMP": str(runner), "CALL_LOG": str(calls),
                    "FAIL_STAGE": failure, "ROUTE_LANE": lane,
                    "HLTHPRT_DB_USER": "postgres", "HLTHPRT_DB_PASSWORD": "synthetic",
                    "WHEEL_INSTALLED": str(root / "installed"), "EXPORTS_CHECKED": str(root / "exports"),
                    "COVERAGE_FILE": ".coverage.postgres.core-ptg", "PYTEST_ADDOPTS": "--cov-append",
                    "HLTHPRT_PTG2_V4_MAP_POSTGRES_TEST": "", "HLTHPRT_PTG2_V4_MIGRATION_POSTGRES_DSN": "",
                    "NETWORK_REGISTRY_TEST_DSN": "",
                }
                script = CHECK_FUNCTIONS + r'''
# Routing fixture isolates the native import/provenance boundary; these placeholders are synthetic.
verify_registry_native_wheel() {
  python -c 'import inspect; import sys; import ptg2_address_canon as native; names = ("plan_registry_ptg_graph_locator_pages", "plan_registry_ptg_graph_member_pages", "verify_registry_ptg_graph_batch") + (("encode_registry_ptg_capture_batch",) if sys.argv[1] == "1" else ()); assert all(inspect.isbuiltin(getattr(native, name, None)) for name in names), "Synthetic native boundary is incomplete"' "$2"
}
git() {
  case "$1" in
    rev-parse) [ "$FAIL_STAGE" != identity ] || { printf wrong; return; }; printf '%s\n' "$SOURCE_SHA" ;;
    diff) if [[ "$*" = *--cached* ]]; then [ "$FAIL_STAGE" != staged ] || return 17;
          else [ "$FAIL_STAGE" != dirty ] || return 17; fi ;;
    ls-files) printf 'tracked\t%s\n' "$*" >> "$CALL_LOG"; [ "$FAIL_STAGE" != untracked ] || return 17 ;;
    *) return 99 ;;
  esac
}
python() {
  if [[ "$*" = '-m maturin build '* ]]; then
    printf 'build\t%s\n' "$*" >> "$CALL_LOG"
    [ "$FAIL_STAGE" != build ] || return 17
    touch "${!#}/synthetic.whl"
  elif [ "$1" = -c ]; then
    test -f "$WHEEL_INSTALLED" || return 23
    printf 'exports\n' >> "$CALL_LOG"
    [ "$FAIL_STAGE" != exports ] || return 29
    command python3 "$@" || return $?
    touch "$EXPORTS_CHECKED"
  else
    command python3 "$@"
  fi
}
uv() {
  printf 'uv\t%s\n' "$*" >> "$CALL_LOG"
  [ "$FAIL_STAGE" != install ] || return 17
  touch "$WHEEL_INSTALLED"
}
timeout() {
  if [[ "$*" = *test_registry_ptg_graph_reader_postgres.py* ]]; then
    test -f "$WHEEL_INSTALLED" && test -f "$EXPORTS_CHECKED" || return 23
    printf 'native\t%s\t%s\t%s\t%s\t%s\t%s\n' "$HLTHPRT_PTG2_V4_MAP_POSTGRES_TEST" \
      "$HLTHPRT_PTG2_V4_MIGRATION_POSTGRES_DSN" "$NETWORK_REGISTRY_TEST_DSN" \
      "$COVERAGE_FILE" "$PYTEST_ADDOPTS" "$*" >> "$CALL_LOG"
    [ "$FAIL_STAGE" != tests ] || return 31
    command python3 - "${!#}" "$@" <<'PY'
import os
import pathlib
import sys
import xml.etree.ElementTree as ET
path = pathlib.Path(sys.argv[1])
stage = os.environ["FAIL_STAGE"]
if stage in ("empty-report", "invalid-report", "large-report"):
    path.write_text({"empty-report": "", "invalid-report": "<invalid", "large-report": "x" * (16 * 1024 * 1024 + 1)}[stage])
else:
    modules = [arg for arg in sys.argv[2:] if arg.startswith("tests/") and arg.endswith(".py")]
    if stage == "missing-office-report":
        modules.remove("tests/test_registry_ptg_office_capture_postgres.py")
    if stage == "missing-witness-report":
        modules.remove("tests/test_registry_ptg_office_witness_postgres.py")
    if stage == "no-tests":
        modules = []
    report = ET.Element("testsuites")
    suite = ET.SubElement(report, "testsuite", tests=str(len(modules) + (stage == "bad-count")),
                          skipped="1" if stage == "summary-skipped" else "0", errors="0", failures="0")
    for index, module in enumerate(modules):
        case = ET.SubElement(suite, "testcase", name="synthetic_native_test",
                             classname=module.removesuffix(".py").replace("/", "."))
        if index == 0 and stage in ("skipped", "error", "failure"):
            ET.SubElement(case, stage)
    ET.ElementTree(report).write(path, encoding="utf-8")
PY
  fi
}
rm() {
  if [[ "$FAIL_STAGE" = report-cleanup && "${!#}" = *"/healthcare-registry-scope."* ]]; then return 23; fi
  command rm "$@"
}
run_scoped_archive_postgres() { :; }
run_scoped_archive_postgres_body() { run_scoped_archive_postgres "$@"; }
create_test_database() { :; }
drop_test_database() { :; }
psql() { return 99; }
ci_phase_begin source-review-route
run_core_postgres postgresql://postgres@127.0.0.1:5432/test "$ROUTE_LANE"
ci_phase_end
'''
                result = bash_script(input=script, cwd=source, env=environment,
                                        capture_output=True, text=True, timeout=15)
                self.assertEqual(result.returncode, expected, result.stderr)
                endings = [line for line in result.stdout.splitlines() if line.startswith("CI_PHASE end name=source-review-route ")]
                self.assertEqual(len(endings), 1, result.stdout)
                self.assertTrue(endings[0].endswith(f"exit_code={expected}"), result.stdout)
                if missing or failure in {"symlink", "dangling-office", "witness-symlink", "dangling-witness"}:
                    self.assertIn("Incomplete registry source review capability", result.stderr)
                events = calls.read_text().splitlines()
                if missing or failure in {"identity", "dirty", "staged", "untracked", "symlink", "dangling-office", "witness-symlink", "dangling-witness"} or lane != "core-ptg":
                    self.assertFalse(any(event.startswith(("build", "uv", "exports", "native")) for event in events))
                else:
                    builds = [event for event in events if event.startswith("build\t")]
                    self.assertEqual(len(builds), 1)
                    self.assertIn("--locked --features python-extension", builds[0])
                    self.assertNotIn("--release", builds[0])
                    native = [event.split("\t") for event in events if event.startswith("native\t")]
                    export_failures = {*REGISTRY_PTG_GRAPH_EXPORTS, "encode_registry_ptg_capture_batch",
                                       *(name + ":non-builtin" for name in (*REGISTRY_PTG_GRAPH_EXPORTS, "encode_registry_ptg_capture_batch")),
                                       "encode_registry_ptg_capture_batch:not-callable", "exports", "build", "install"}
                    self.assertEqual(len(native), int(failure not in export_failures))
                    tracked = [shlex.split(event.split("\t", 1)[1]) for event in events if event.startswith("tracked\t")]
                    self.assertEqual(tracked, [["ls-files", "--error-unmatch", *capability]])
                    if native:
                        dsn = "postgresql://postgres@127.0.0.1:5432/test"
                        self.assertEqual(native[0][1:6], ["1", dsn, dsn, environment["COVERAGE_FILE"], "--cov-append"])
                        arguments = shlex.split(native[0][6])
                        selected = (*REGISTRY_PTG_SCOPE_TESTS, *((REGISTRY_PTG_OFFICE_TEST,) if office else ()),
                                    *((REGISTRY_PTG_OFFICE_WITNESS_TEST,) if witness else ()))
                        self.assertEqual(arguments[:-2], ["--foreground", "420s", "python", "-m", "pytest", "-q", *selected])
                        self.assertEqual(arguments[-2], "--junitxml")
                        self.assertEqual(Path(arguments[-1]).parent, runner)
                        self.assertLess(events.index("exports"), events.index("\t".join(native[0])))
                leftovers = list(runner.iterdir())
                if failure == "report-cleanup":
                    self.assertEqual(len(leftovers), 1)
                    self.assertTrue(leftovers[0].name.startswith("healthcare-registry-scope."))
                    leftovers[0].unlink()
                self.assertFalse(list(runner.iterdir()))

    def test_registry_scope_absent_capability_preserves_older_source(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary)
            (source / "tests").mkdir()
            (source / "tests/test_registry_ptg_cohort_authority_postgres.py").touch()
            script = CHECK_FUNCTIONS + "\ngit() { return 97; }\ninstall_address_canon_wheel() { return 98; }\nrun_registry_ptg_scope_postgres synthetic\n"
            result = bash_script(input=script, cwd=source,
                                    env={**os.environ, "SOURCE_ROOT": str(source), "CI_ROOT": str(ROOT)},
                                    capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_source_profile_postgres_suites_use_one_isolated_profile_database(self):
        test_paths = (
            "tests/test_source_profile_result_archive_postgres.py",
            "tests/test_source_profile_ancestry_postgres.py",
            "tests/test_source_profile_pin_migration_postgres.py",
        )
        for fail in (False, True):
            with self.subTest(fail=fail), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                source = root / "source"
                (source / "tests").mkdir(parents=True)
                for test_path in test_paths:
                    (source / test_path).write_text("# synthetic PostgreSQL test\n", encoding="utf-8")
                call_log = root / "calls"
                dsn = "postgresql://postgres:postgres@localhost:5432/ptg2_v3_lifecycle_test_ci_runner"
                env = {
                    **os.environ,
                    "SOURCE_ROOT": str(source),
                    "CI_ROOT": str(ROOT),
                    "CI_DEPS_READY": "1",
                    "COVERAGE_BASE_SHA": "a" * 40,
                    "CALL_LOG": str(call_log),
                    "ROUTE_FAILURE": "1" if fail else "0",
                }
                script = CHECK_FUNCTIONS + r'''
mapfile() { capacity_tests=(tests/test_capacity_placeholder.py); }
prepare_debug_rust_binaries() { :; }
install_address_canon_wheel() { :; }
create_test_database() { printf 'create\t%s\n' "$1" >> "$CALL_LOG"; }
drop_test_database() { printf 'drop\t%s\n' "$1" >> "$CALL_LOG"; }
python() {
  printf '%s\t%s\n' "${HLTHPRT_SOURCE_PROFILE_ARCHIVE_TEST_DSN:-}" "$*" >> "$CALL_LOG"
  if [[ "$*" = *"-m pytest -q tests/test_source_profile_result_archive_postgres.py"* \
        && "$ROUTE_FAILURE" = 1 ]]; then
    return 23
  fi
}
timeout() { shift 2; "$@"; }
run_python_main 0
run_provider_profile_postgres "postgresql://postgres:postgres@localhost:5432/ptg2_v3_lifecycle_test_ci_runner" profile-publication
'''
                result = bash_script(input=script, cwd=source, env=env, capture_output=True, text=True
                )
                self.assertEqual(result.returncode == 0, not fail, result.stderr)
                calls = call_log.read_text().splitlines()
                main_call = next(call for call in calls if "--ci-shard-count 6" in call)
                for test_path in test_paths:
                    self.assertIn(f"--ignore {test_path}", main_call)
                profile_call = next(
                    call for call in calls if "-m pytest -q tests/test_source_profile_result_archive_postgres.py" in call
                )
                for test_path in test_paths:
                    self.assertIn(test_path, profile_call)
                profile_dsn = profile_call.split("\t", 1)[0]
                self.assertRegex(profile_dsn, rf"^{dsn.rsplit('/', 1)[0]}/hc_source_profile_[0-9a-f]{{32}}$")
                database = profile_dsn.rsplit("/", 1)[1]
                self.assertEqual(calls.count(f"create\t{database}"), 1)
                self.assertEqual(calls.count(f"drop\t{database}"), 1)
                self.assertLess(calls.index(f"create\t{database}"), calls.index(profile_call))
                self.assertGreater(calls.index(f"drop\t{database}"), calls.index(profile_call))

    def test_fast_quality_preserves_checks_without_reinstalling_the_runtime(self):
        with tempfile.TemporaryDirectory() as temporary:
            environment = {**os.environ, "SOURCE_ROOT": temporary, "CI_ROOT": str(ROOT), "BASE_SHA": "a" * 40}
            script = CHECK_FUNCTIONS + r'''
commit_message_policy() { printf 'commit policy\n'; }
prepare_python_environment() { printf 'quality environment\n'; }
install_python_dependencies() { printf 'runtime dependencies\n'; return 17; }
uv() { printf 'uv %s\n' "$*"; }
python() { printf 'python %s\n' "$*"; }
run_quality
'''
            result = bash_script(input=script, env=environment, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        for retained in ("commit policy", "requirements-python-quality.lock", "--require-hashes",
                         "python_format.py", "compileall", "coverage_reports.py --check",
                         "request_time_external_call_guard.py"):
            self.assertIn(retained, result.stdout)
        self.assertNotIn("ruff check --no-cache .", CHECK_FUNCTIONS)
        for moved in ("runtime dependencies", "readability_budget.py", "test_coverage_forecast.py",
                      "provider_directory_runtime_contract.py", "generate_provider_directory_support_docs.py"):
            self.assertNotIn(moved, result.stdout)

    def test_quality_stops_after_changed_file_lint_failure(self):
        with tempfile.TemporaryDirectory() as temporary:
            environment = {**os.environ, "SOURCE_ROOT": temporary, "CI_ROOT": str(ROOT), "BASE_SHA": "a" * 40}
            script = CHECK_FUNCTIONS + r'''
commit_message_policy() { :; }
prepare_python_environment() { :; }
uv() { :; }
python() {
  printf 'python %s\n' "$*"
  case "$1" in
    */python_format.py) return 23 ;;
  esac
}
run_quality
'''
            result = bash_script(input=script, env=environment, capture_output=True, text=True)
        self.assertEqual(result.returncode, 23, result.stderr)
        self.assertIn("python_format.py", result.stdout)
        for later_stage in ("compileall", "coverage_reports.py", "request_time_external_call_guard.py"):
            self.assertNotIn(later_stage, result.stdout)

    def test_runtime_contracts_remain_mandatory_in_the_api_lane(self):
        with tempfile.TemporaryDirectory() as temporary:
            environment = {**os.environ, "SOURCE_ROOT": temporary, "CI_ROOT": str(ROOT)}
            script = CHECK_FUNCTIONS + r'''
install_python_dependencies() { printf 'runtime dependencies\n'; }
run_added_python_inference() { printf 'added-file native inference\n'; }
run_python_inference() { printf 'runtime-aware native inference\n'; }
run_runtime_contracts() { printf 'runtime import contracts\n'; }
python() { printf 'python %s\n' "$*"; }
timeout() { printf 'timeout %s\n' "$*"; }
run_api_contract
'''
            result = bash_script(input=script, env=environment, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        for retained in ("runtime dependencies", "added-file native inference", "runtime-aware native inference",
                         "runtime import contracts", "provider_directory_runtime_contract.py",
                         "generate_provider_directory_support_docs.py --check", "tests/test_openapi_spec.py",
                         "tests/test_formulary_fhir_openapi.py", "tests/test_api_init_and_utils.py", "tests/test_healthcheck.py"):
            self.assertIn(retained, result.stdout)
        self.assertLess(result.stdout.index("runtime dependencies"), result.stdout.index("added-file native inference"))
        self.assertLess(result.stdout.index("added-file native inference"), result.stdout.index("runtime-aware native inference"))
        self.assertLess(result.stdout.index("runtime-aware native inference"), result.stdout.index("runtime import contracts"))
        workflow = yaml.safe_load((ROOT / ".github/workflows/healthcare.yml").read_text())
        self.assertIn("measurement", workflow["jobs"]["source-validation"]["needs"])
        self.assertIn("readability-preflight", workflow["jobs"]["measurement"]["needs"])
        self.assertIn("api-contract", workflow["jobs"]["measurement"]["needs"])
        main = CHECK_FUNCTIONS.split("run_python_main() {", 1)[1].split("\n}\n", 1)[0]
        self.assertNotIn("test_coverage_forecast.py", main)
        self.assertIn("--ci-shard-count 6", main)

    def test_runtime_contract_modules_fail_closed_without_creating_a_tool_environment(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary)
            environment = {**os.environ, "SOURCE_ROOT": str(source), "CI_ROOT": str(ROOT)}
            result = bash_script(input=CHECK_FUNCTIONS + "\nrun_runtime_contracts\n",
                cwd=source, env=environment, capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn("Runtime contract module is missing: api.billing_search_selector_contract", result.stderr)
            self.assertEqual(list(source.iterdir()), [])
        self.assertIn("--member aiohttp.client:ClientSession --member meteorjson:loads --member meteorjson:dumps", CHECK_FUNCTIONS)
        self.assertIn("runtime_imports.py", CHECK_FUNCTIONS)

    def test_inference_environment_creation_failure_keeps_runtime_and_cleans_its_child(self):
        for filename in ("requirements-python-quality.in", "requirements-python-quality.lock"):
            content = (ROOT / "scripts" / filename).read_text()
            self.assertIn("ty==1.5.0", content)
            for removed in ("pylint==", "astroid==", "isort=="):
                self.assertNotIn(removed, content)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            source.mkdir()
            runtime = root / "runtime"
            runtime.mkdir()
            environment = {**os.environ, "SOURCE_ROOT": str(source), "CI_ROOT": str(ROOT),
                           "RUNNER_TEMP": str(root), "VIRTUAL_ENV": str(runtime)}
            script = CHECK_FUNCTIONS + '\nuv() { return 19; }\nrun_python_inference\n'
            result = bash_script(input=script, env=environment, capture_output=True, text=True)
            self.assertEqual(result.returncode, 19, result.stderr)
            self.assertEqual(set(root.iterdir()), {source, runtime})
        self.assertNotIn("sys.path.extend", CHECK_FUNCTIONS)
        self.assertIn("meteorjson.quality_probe_missing_member", CHECK_FUNCTIONS)
        self.assertIn("client.quality_probe_missing_member", CHECK_FUNCTIONS)
        self.assertIn('runtime_python=$(command -v python)', CHECK_FUNCTIONS)
        self.assertIn('--python "$runtime_python"', CHECK_FUNCTIONS)
        self.assertIn("--config-file /dev/null", CHECK_FUNCTIONS)
        self.assertIn("--require-hashes --only-binary=:all:", CHECK_FUNCTIONS)
        self.assertIn("Python runtime dependency inference canary failed (status %s)", CHECK_FUNCTIONS)
        self.assertNotIn("pylint", CHECK_FUNCTIONS)
        self.assertIn("ANN201,ANN202,ANN204,ANN205,ANN206", CHECK_FUNCTIONS)
        self.assertIn("lint.flake8-annotations.suppress-none-returning=false", CHECK_FUNCTIONS)

    def test_inference_hashed_install_failure_cleans_only_its_child(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source, runtime = root / "source", root / "runtime"
            source.mkdir()
            runtime.mkdir()
            marker = runtime / "preserved"
            marker.write_text("runtime state")
            environment = {**os.environ, "SOURCE_ROOT": str(source), "CI_ROOT": str(ROOT),
                           "RUNNER_TEMP": str(root), "VIRTUAL_ENV": str(runtime)}
            script = CHECK_FUNCTIONS + r'''
uv() {
  if [[ "$*" = *" venv "* ]]; then
    local last
    for last; do :; done
    mkdir -p "$last"
  else
    return 23
  fi
}
run_python_inference
'''
            result = bash_script(input=script, env=environment, capture_output=True, text=True)
            self.assertEqual(result.returncode, 23, result.stderr)
            self.assertEqual(set(root.iterdir()), {source, runtime})
            self.assertEqual(marker.read_text(), "runtime state")

    def test_inference_targets_fail_closed_before_running_native_tools(self):
        targets = CHECK_FUNCTIONS.split("local -a inference_targets=(", 1)[1].split("  )", 1)[0].split()
        modules = CHECK_FUNCTIONS.split("local -a modules=(", 1)[1].split("  )", 1)[0].split()
        self.assertEqual(len(targets), 11)
        self.assertEqual(set(targets), {module.replace(".", "/") + ".py" for module in modules})
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            source.mkdir()
            for target in targets:
                path = source / target
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
            test_path = f"{Path(sys.executable).parent}{os.pathsep}{os.environ.get('PATH', '')}"
            environment = {
                **os.environ,
                "PATH": test_path,
                "SOURCE_ROOT": str(source),
                "CI_ROOT": str(ROOT),
                "RUNNER_TEMP": str(root),
            }
            script = CHECK_FUNCTIONS + r'''
uv() { :; }
run_python_inference
'''
            for target in targets:
                with self.subTest(target=target):
                    (source / target).unlink()
                    result = bash_script(input=script,
                        check=False,
                        cwd=source,
                        env=environment,
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertIn(f"Python inference target is missing: {target}", result.stderr)
                    self.assertEqual(set(root.iterdir()), {source})
                    (source / target).touch()
        self.assertNotIn("process/fhir_request_failure_policy.py", CHECK_FUNCTIONS)

    def test_inference_package_targets_fail_closed_and_cover_clean_packages(self):
        targets = CHECK_FUNCTIONS.split("local -a inference_targets=(", 1)[1].split("  )", 1)[0].split()
        required_packages = CHECK_FUNCTIONS.split("local -a required_ty_packages=(", 1)[1].split("  )", 1)[0].split()
        optional_packages = CHECK_FUNCTIONS.split("local -a optional_ty_packages=(", 1)[1].split("  )", 1)[0].split()
        self.assertEqual(required_packages, ["db/models", "scripts/readability", "scripts/ci"])
        self.assertEqual(
            optional_packages,
            [
                "api/control",
                "api/http",
                "api/npi",
                "api/plan_pricing",
                "api/pricing",
                "api/ptg_serving",
                "process/discovery",
                "process/importers",
                "process/profiles",
                "process/ptg_pipeline",
                "process/reference_archive",
                "process/registry",
                "support/custom_import_preflight",
            ],
        )
        self.assertEqual(optional_packages, sorted(optional_packages))
        self.assertEqual(len(optional_packages), len(set(optional_packages)))
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            source.mkdir()
            subprocess.run(["git", "init", "-q"], cwd=source, check=True)
            for key, value in (("user.name", "CI Test"), ("user.email", "ci@example.invalid")):
                subprocess.run(["git", "config", key, value], cwd=source, check=True)
            for target in targets:
                path = source / target
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("VALUE = 1\n", encoding="utf-8")
            for package in (*required_packages, *optional_packages):
                pkg_file = source / package / "sample.py"
                pkg_file.parent.mkdir(parents=True, exist_ok=True)
                pkg_file.write_text("VALUE = 1\n", encoding="utf-8")
            nested_optional = source / "process/importers/nested/leaf.py"
            nested_optional.parent.mkdir(parents=True, exist_ok=True)
            nested_optional.write_text("VALUE = 1\n", encoding="utf-8")
            # Even with a blanket .gitignore, tracked regular files must still be enumerated explicitly.
            (source / ".gitignore").write_text("db/models/\n", encoding="utf-8")
            subprocess.run(["git", "add", "-f", "."], cwd=source, check=True)
            subprocess.run(["git", "commit", "-qm", "seed"], cwd=source, check=True)
            test_path = f"{Path(sys.executable).parent}{os.pathsep}{os.environ.get('PATH', '')}"
            environment = {
                **os.environ,
                "PATH": test_path,
                "SOURCE_ROOT": str(source),
                "CI_ROOT": str(ROOT),
                "RUNNER_TEMP": str(root),
            }
            script = CHECK_FUNCTIONS + "\nuv() { :; }\nrun_python_inference\n"
            for package in required_packages:
                with self.subTest(missing_package=package):
                    shutil.rmtree(source / package)
                    result = bash_script(
                        input=script,
                        check=False,
                        cwd=source,
                        env=environment,
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertIn(f"Python inference package target is missing: {package}", result.stderr)
                    subprocess.run(["git", "checkout", "--", package], cwd=source, check=True)

            # An empty directory with no tracked Python files fails closed.
            subprocess.run(["git", "rm", "-q", "scripts/ci/sample.py"], cwd=source, check=True)
            (source / "scripts/ci").mkdir(parents=True, exist_ok=True)
            empty_res = bash_script(input=script, check=False, cwd=source, env=environment, capture_output=True, text=True)
            self.assertEqual(empty_res.returncode, 2, empty_res.stderr)
            self.assertIn("has no tracked Python files: scripts/ci", empty_res.stderr)
            subprocess.run(["git", "checkout", "HEAD", "--", "scripts/ci"], cwd=source, check=True)

            # Verify tracked files (including gitignored db/models/sample.py and nested optional modules)
            # and --extra-search-path are passed to ty with exact target sets and no duplicates.
            log_file = root / "pkg_ty.log"
            mock_script = CHECK_FUNCTIONS + f'''
uv() {{
  if [[ "$*" = *" venv "* ]]; then
    local last
    for last; do :; done
    mkdir -p "$last/bin"
    cat > "$last/bin/ruff" <<'MOCKRUFF'
#!/usr/bin/env bash
exit 0
MOCKRUFF
    cat > "$last/bin/ty" <<'MOCKTY'
#!/usr/bin/env bash
printf '%s\\n' "$*" >> "{log_file}"
if [[ "$*" = *"quality_inference_probe.py"* ]]; then
  printf 'error[missing-attribute] Module `aiohttp.client` has no member `quality_probe_missing_member`\\n'
  printf 'error[missing-attribute] Module `meteorjson` has no member `quality_probe_missing_member`\\n'
  exit 1
fi
exit 0
MOCKTY
    chmod +x "$last/bin/ruff" "$last/bin/ty"
  fi
}}
run_python_inference
'''

            def read_ty_check_args() -> tuple[list[str], list[str]]:
                lines = log_file.read_text(encoding="utf-8").splitlines()
                self.assertEqual(len(lines), 2, lines)
                tokens = lines[1].split()
                no_progress_idx = tokens.index("--no-progress")
                return tokens[: no_progress_idx + 1], tokens[no_progress_idx + 1 :]

            ok_res = bash_script(input=mock_script, cwd=source, env=environment, capture_output=True, text=True)
            self.assertEqual(ok_res.returncode, 0, ok_res.stderr)
            self.assertEqual(set(root.iterdir()), {source, log_file})
            ok_flags, ok_targets = read_ty_check_args()
            self.assertIn("--extra-search-path", ok_flags)
            self.assertIn("support/custom_import_preflight", ok_flags)
            expected_all_targets = [
                *targets,
                *(f"{package}/sample.py" for package in required_packages),
                *(
                    path
                    for package in optional_packages
                    for path in (
                        ["process/importers/nested/leaf.py", "process/importers/sample.py"]
                        if package == "process/importers"
                        else [f"{package}/sample.py"]
                    )
                ),
            ]
            self.assertEqual(ok_targets, expected_all_targets)

            # Absent optional packages (including all optional packages on older checkouts) are skipped cleanly.
            log_file.unlink()
            for package in optional_packages:
                subprocess.run(["git", "rm", "-rq", package], cwd=source, check=True)
            none_opt_res = bash_script(input=mock_script, cwd=source, env=environment, capture_output=True, text=True)
            self.assertEqual(none_opt_res.returncode, 0, none_opt_res.stderr)
            self.assertEqual(set(root.iterdir()), {source, log_file})
            none_flags, none_targets = read_ty_check_args()
            self.assertNotIn("--extra-search-path", none_flags)
            self.assertNotIn("support/custom_import_preflight", none_flags)
            self.assertEqual(
                none_targets,
                [*targets, *(f"{package}/sample.py" for package in required_packages)],
            )

            # Partial optional package presence checks present directories recursively and skips absent ones.
            log_file.unlink()
            present_optional = ("api/http", "process/importers")
            for package in present_optional:
                subprocess.run(["git", "checkout", "HEAD", "--", package], cwd=source, check=True)
            partial_res = bash_script(input=mock_script, cwd=source, env=environment, capture_output=True, text=True)
            self.assertEqual(partial_res.returncode, 0, partial_res.stderr)
            self.assertEqual(set(root.iterdir()), {source, log_file})
            partial_flags, partial_targets = read_ty_check_args()
            self.assertNotIn("--extra-search-path", partial_flags)
            self.assertNotIn("support/custom_import_preflight", partial_flags)
            self.assertEqual(
                partial_targets,
                [
                    *targets,
                    *(f"{package}/sample.py" for package in required_packages),
                    "api/http/sample.py",
                    "process/importers/nested/leaf.py",
                    "process/importers/sample.py",
                ],
            )
            log_file.unlink()

            # Present optional directory with no tracked Python files (even alongside a sibling file sharing
            # its prefix), regular file, or symlink fails closed and leaves no temp directory behind.
            (source / "api/plan_pricing").mkdir(parents=True, exist_ok=True)
            empty_opt = bash_script(input=script, check=False, cwd=source, env=environment, capture_output=True, text=True)
            self.assertEqual(empty_opt.returncode, 2, empty_opt.stderr)
            self.assertIn("has no tracked Python files: api/plan_pricing", empty_opt.stderr)
            self.assertEqual(set(root.iterdir()), {source})
            (source / "api/plan_pricing").rmdir()

            (source / "api/control").write_text("not a dir\n", encoding="utf-8")
            file_opt = bash_script(input=script, check=False, cwd=source, env=environment, capture_output=True, text=True)
            self.assertEqual(file_opt.returncode, 2, file_opt.stderr)
            self.assertIn("is not a directory: api/control", file_opt.stderr)
            self.assertEqual(set(root.iterdir()), {source})
            (source / "api/control").unlink()

            (source / "api/control").symlink_to("http")
            link_opt = bash_script(input=script, check=False, cwd=source, env=environment, capture_output=True, text=True)
            self.assertEqual(link_opt.returncode, 2, link_opt.stderr)
            self.assertIn("must not be a symlink: api/control", link_opt.stderr)
            self.assertEqual(set(root.iterdir()), {source})
            (source / "api/control").unlink()

            # Present optional package containing a tracked non-regular Python symlink fails closed.
            (source / "api/http/bad_link.py").symlink_to("sample.py")
            subprocess.run(["git", "add", "api/http/bad_link.py"], cwd=source, check=True)
            bad_member = bash_script(input=script, check=False, cwd=source, env=environment, capture_output=True, text=True)
            self.assertEqual(bad_member.returncode, 2, bad_member.stderr)
            self.assertIn("contains non-regular path (120000): api/http/bad_link.py", bad_member.stderr)
            self.assertEqual(set(root.iterdir()), {source})
            subprocess.run(["git", "rm", "-fq", "api/http/bad_link.py"], cwd=source, check=True)

    def test_added_python_inference_checks_only_new_product_files_and_fails_closed(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            source.mkdir()
            subprocess.run(["git", "init", "-q"], cwd=source, check=True)
            for key, value in (("user.name", "CI Test"), ("user.email", "ci@example.invalid")):
                subprocess.run(["git", "config", key, value], cwd=source, check=True)
            (source / "README.md").write_text("seed\n", encoding="utf-8")
            (source / "process").mkdir()
            (source / "process/was_link.py").symlink_to("README.md")
            subprocess.run(["git", "add", "README.md", "process/was_link.py"], cwd=source, check=True)
            subprocess.run(["git", "commit", "-qm", "seed"], cwd=source, check=True)
            base_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=source, text=True).strip()

            test_path = f"{Path(sys.executable).parent}{os.pathsep}{os.environ.get('PATH', '')}"
            base_env = {
                **os.environ,
                "PATH": test_path,
                "SOURCE_ROOT": str(source),
                "CI_ROOT": str(ROOT),
                "RUNNER_TEMP": str(root),
            }
            base_env.pop("BASE_SHA", None)

            # Missing or invalid BASE_SHA fails closed.
            missing_base = bash_script(
                input=CHECK_FUNCTIONS + "\nrun_added_python_inference\n",
                cwd=source,
                env=base_env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(missing_base.returncode, 2, missing_base.stderr)
            self.assertIn("BASE_SHA must be set", missing_base.stderr)

            bad = bash_script(
                input=CHECK_FUNCTIONS + "\nrun_added_python_inference\n",
                cwd=source,
                env={**base_env, "BASE_SHA": "not-a-sha"},
                capture_output=True,
                text=True,
            )
            self.assertEqual(bad.returncode, 2, bad.stderr)
            self.assertIn("full lowercase commit SHA", bad.stderr)

            # Added test or migration files do not trigger added-file ty venv setup and clean up temp dir.
            (source / "tests").mkdir()
            (source / "tests/test_example.py").write_text("x = 1\n", encoding="utf-8")
            (source / "alembic/versions").mkdir(parents=True)
            (source / "alembic/versions/20261230_demo.py").write_text("x = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "tests/test_example.py", "alembic/versions/20261230_demo.py"], cwd=source, check=True)
            subprocess.run(["git", "commit", "-qm", "add test and migration"], cwd=source, check=True)
            skip_script = CHECK_FUNCTIONS + "\nuv() { echo UNEXPECTED_UV >&2; return 99; }\nrun_added_python_inference\n"
            skipped = bash_script(
                input=skip_script,
                cwd=source,
                env={**base_env, "BASE_SHA": base_sha},
                capture_output=True,
                text=True,
            )
            self.assertEqual(skipped.returncode, 0, skipped.stderr)
            self.assertNotIn("UNEXPECTED_UV", skipped.stderr)
            self.assertEqual(set(root.iterdir()), {source})

            # Added symlink under a product root fails closed instead of silently skipping.
            (source / "api").mkdir()
            (source / "api/bad_link.py").symlink_to("../README.md")
            subprocess.run(["git", "add", "api/bad_link.py"], cwd=source, check=True)
            subprocess.run(["git", "commit", "-qm", "add symlink"], cwd=source, check=True)
            symlink_res = bash_script(
                input=CHECK_FUNCTIONS + "\nrun_added_python_inference\n",
                cwd=source,
                env={**base_env, "BASE_SHA": base_sha},
                capture_output=True,
                text=True,
            )
            self.assertEqual(symlink_res.returncode, 2, symlink_res.stderr)
            self.assertIn("non-regular mode (120000)", symlink_res.stderr)
            subprocess.run(["git", "reset", "--hard", "HEAD~1"], cwd=source, check=True)

            # Added product file + symlink-to-regular-file type change (T) are both checked by ty.
            (source / "process/new_pkg").mkdir(parents=True)
            (source / "process/new_pkg/clean.py").write_text("def add(left: int, right: int) -> int:\n    return left + right\n", encoding="utf-8")
            (source / "process/was_link.py").unlink()
            (source / "process/was_link.py").write_text("VALUE: int = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "process/new_pkg/clean.py", "process/was_link.py"], cwd=source, check=True)
            subprocess.run(["git", "commit", "-qm", "add product module and replace symlink"], cwd=source, check=True)
            log_file = root / "ty.log"
            mock_script = CHECK_FUNCTIONS + f'''
uv() {{
  if [[ "$*" = *" venv "* ]]; then
    local last
    for last; do :; done
    mkdir -p "$last/bin"
    cat > "$last/bin/ty" <<'MOCKTY'
#!/usr/bin/env bash
printf '%s\\n' "$*" >> "{log_file}"
if [[ "$*" = *"quality_inference_probe.py"* ]]; then
  printf 'error[missing-attribute] Module `aiohttp.client` has no member `quality_probe_missing_member`\\n'
  printf 'error[missing-attribute] Module `meteorjson` has no member `quality_probe_missing_member`\\n'
  exit 1
fi
exit "${{MOCK_TY_EXIT:-0}}"
MOCKTY
    chmod +x "$last/bin/ty"
  fi
}}
run_added_python_inference
'''
            checked = bash_script(
                input=mock_script,
                cwd=source,
                env={**base_env, "BASE_SHA": base_sha},
                capture_output=True,
                text=True,
            )
            self.assertEqual(checked.returncode, 0, checked.stderr)
            self.assertEqual(set(root.iterdir()), {source, log_file})
            log_lines = log_file.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(log_lines), 2)
            self.assertIn("process/new_pkg/clean.py", log_lines[1])
            self.assertIn("process/was_link.py", log_lines[1])
            self.assertNotIn("tests/test_example.py", log_lines[1])
            self.assertNotIn("alembic/versions/20261230_demo.py", log_lines[1])

            failed = bash_script(
                input=mock_script,
                cwd=source,
                env={**base_env, "BASE_SHA": base_sha, "MOCK_TY_EXIT": "1"},
                capture_output=True,
                text=True,
            )
            self.assertEqual(failed.returncode, 1, failed.stderr)
            self.assertEqual(set(root.iterdir()), {source, log_file})

    def test_native_inference_rejects_invalid_operations(self):
        cases = (
            ("result = -'value'\n", "unsupported-operator"),
            ("class Box: pass\nBox().missing_member\n", "missing-attribute"),
            ("from pathlib import definitely_missing_name\n", "missing-module-member"),
            ("def target(value): return value\ntarget()\n", "missing-argument"),
            ("def target(**values): return values\ntarget(**42)\n", "invalid-argument-type"),
            ("for value in 42: pass\n", "not-iterable"),
            ("value = 42\nvalue()\n", "not-callable"),
            ("def target(value): return value\ntarget(value=1, **{'value': 2})\n", "parameter-already-assigned"),
            ("def target(value): return value\ntarget(1, 2)\n", "too-many-positional-arguments"),
            ("def target(value): return value\ntarget(value=1, missing=2)\n", "unknown-argument"),
            ("value = 42\nresult = value[0]\n", "not-subscriptable"),
            ("value = (1, 2)\nvalue[0] = 3\n", "invalid-assignment"),
            ("result = 1 + 'value'\n", "unsupported-operator"),
            ("value = (1, 2)\ndel value[0]\n", "not-subscriptable"),
            ("result = 1 in 42\n", "unsupported-operator"),
        )
        ty = Path(sys.executable).with_name("ty")
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "synthetic_contract.py"
            for content, rule in cases:
                with self.subTest(rule=rule, content=content):
                    source.write_text(content)
                    result = subprocess.run(
                        [str(ty), "check", "--config-file", os.devnull, "--python", sys.executable,
                         "--output-format", "concise", "--no-progress", str(source)],
                        capture_output=True, text=True,
                    )
                    self.assertEqual(result.returncode, 1, result.stderr)
                    self.assertIn(f"[{rule}]", result.stdout)

    def test_native_none_assignment_policy_and_return_guard(self):
        ty, ruff = (Path(sys.executable).with_name(name) for name in ("ty", "ruff"))
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "synthetic_contract.py"
            content = "def bare(): pass\ndef annotated() -> None: pass\na = bare()\nb = annotated()\n"
            source.write_text(content)
            ty_command = [str(ty), "check", "--config-file", os.devnull, "--python", sys.executable,
                          "--output-format", "concise", "--no-progress", str(source)]
            result = subprocess.run(ty_command, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            source.write_text(content + "value = b[0]\n")
            result = subprocess.run(ty_command, capture_output=True, text=True)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn("[not-subscriptable]", result.stdout)
            source.write_text("""def public(): pass  # noqa: ANN201
def _private(): pass
class Box:
    def __init__(self): pass
    @staticmethod
    def static(): pass
    @classmethod
    def class_method(cls): pass
""")
            result = subprocess.run(
                [str(ruff), "check", "--isolated", "--no-cache", "--ignore-noqa", "--select",
                 "ANN201,ANN202,ANN204,ANN205,ANN206", "--config",
                 "lint.flake8-annotations.suppress-none-returning=false", str(source)],
                capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 1, result.stderr)
            for rule in ("ANN201", "ANN202", "ANN204", "ANN205", "ANN206"):
                self.assertIn(rule, result.stdout)

    def test_state_profile_native_selection_is_source_aware_and_has_database_dsn(self):
        profile_paths = (
            "tests/test_provider_directory_profile_bounded_capacity_postgres.py",
            "tests/test_tennessee_profile_registry.py",
            "tests/test_tennessee_profile_store.py",
        )
        native_modules = (
            "rhode_island_profile_registry",
            "rhode_island_profile_store",
            "new_york_profile_registry",
            "new_york_profile_store",
        )
        native_paths = tuple(f"tests/test_{name}_postgres.py" for name in native_modules)
        cases = [((), (), None), (profile_paths, (), None)]
        cases += [((path,), (name,), None) for name, path in zip(native_modules, native_paths)]
        cases.append((profile_paths + native_paths, native_modules, None))
        cases += [((), (name,), name) for name in native_modules]
        for present_paths, present_modules, missing_test in cases:
            with self.subTest(modules=present_modules, missing=missing_test), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                (root / "tests").mkdir()
                (root / "process").mkdir()
                retained_path = "tests/test_provider_profile_massachusetts_postgres.py"
                for relative in (retained_path, *present_paths):
                    (root / relative).touch()
                for name in present_modules:
                    (root / "process" / f"{name}.py").touch()
                command = root / "timeout"
                command.write_text(
                    '#!/bin/sh\n'
                    'printf "%s\\0" "${HLTHPRT_PROVIDER_DIRECTORY_PROFILE_POSTGRES_DSN:-}" "$@" >> "$CAPTURE"\n'
                    'printf "\\n" >> "$CAPTURE"\n'
                )
                command.chmod(0o755)
                capture = root / "calls"
                environment = {**os.environ, "SOURCE_ROOT": str(root), "CI_ROOT": str(ROOT),
                    "PATH": str(root) + os.pathsep + os.environ["PATH"], "CAPTURE": str(capture),
                    "HLTHPRT_DB_PASSWORD": "synthetic"}
                environment.pop("HLTHPRT_PROVIDER_DIRECTORY_PROFILE_POSTGRES_DSN", None)
                result = bash_script(input=CHECK_FUNCTIONS + "\ncreate_test_database() { :; }\n"
                     "drop_test_database() { :; }\nrun_provider_profile_postgres postgresql://synthetic/test\n",
                    env=environment, capture_output=True, text=True,
                )
                calls = [line.rstrip("\0").split("\0") for line in capture.read_text().splitlines()]
                calls = calls[2:]  # Two isolated batches run when retired UHC admission tests are absent.
                if missing_test:
                    self.assertEqual(result.returncode, 1, result.stderr)
                    self.assertIn(f"Missing native profile test: tests/test_{missing_test}_postgres.py", result.stderr)
                    self.assertEqual(len(calls), 1)
                    continue
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(len(calls), 2)
                self.assertEqual(calls[1][0], "postgresql://synthetic/test")
                self.assertEqual(calls[1].count(retained_path), 1)
                for relative in profile_paths + native_paths:
                    self.assertNotIn(relative, calls[0])
                    self.assertEqual(calls[1].count(relative), int(relative in present_paths))

    def test_rebalanced_isolated_databases_preserve_arguments_and_cleanup_on_failure(self):
        batches = (
            ("control_imports_test_ci_runner", "HLTHPRT_DB_DATABASE", (
                "test_control_imports_db.py", "test_import_run_idempotency_scope_postgres.py",
                "test_plan_pricing_idempotency_postgres.py", "test_control_npi_db.py",
                "test_control_import_attempt_fence_db.py")),
            ("uhc_retained_admission_test_ci_runner", "HLTHPRT_UHC_RETAINED_ADMISSION_POSTGRES_DSN", (
                "test_uhc_retained_admission_postgres.py", "test_uhc_retained_admission_concurrency_postgres.py")),
            ("ptg_frozen_binding_test_ci_runner", "HLTHPRT_PTG_FROZEN_BINDING_POSTGRES_DSN", (
                "test_ptg_frozen_binding_postgres.py",)),
        )
        for failure in (None, 0, 1, 2):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                (root / "tests").mkdir()
                for name in batches[1][2]:
                    (root / "tests" / name).write_text("# synthetic test\n", encoding="utf-8")
                command = root / "timeout"
                command.write_text(f"#!{sys.executable}\n" + '''import json, os, sys
with open(os.environ["CAPTURE"], "a") as output:
    output.write(json.dumps([sys.argv[1:], {key: value for key, value in os.environ.items()
        if key.startswith("HLTHPRT_") or key == "PGPASSWORD"}]) + "\\n")
sys.exit(int(os.environ.get("FAIL_FILE", "") in sys.argv[1:]))
''')
                command.chmod(0o755)
                capture, lifecycle = root / "calls", root / "lifecycle"
                environment = {**os.environ, "SOURCE_ROOT": str(root), "CI_ROOT": str(ROOT),
                    "PATH": str(root) + os.pathsep + os.environ["PATH"], "CAPTURE": str(capture),
                    "LIFECYCLE": str(lifecycle), "HLTHPRT_DB_PASSWORD": "synthetic",
                    "FAIL_FILE": "" if failure is None else "tests/" + batches[failure][2][0]}
                script = CHECK_FUNCTIONS + r'''
create_test_database() { printf 'create:%s\n' "$1" >> "$LIFECYCLE"; }
drop_test_database() { printf 'drop:%s\n' "$1" >> "$LIFECYCLE"; }
run_provider_profile_postgres postgresql://synthetic/original
'''
                result = bash_script(input=script, env=environment,
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, int(failure is not None), result.stderr)
                count = 3 if failure is None else failure + 1
                calls = [json.loads(line) for line in capture.read_text().splitlines()]
                self.assertEqual(len(calls), 5 if failure is None else count)
                self.assertEqual(lifecycle.read_text().splitlines(), [event + ":" + database
                    for database, _, _ in batches[:count] for event in ("create", "drop")])
                for (arguments, env), (database, key, files) in zip(calls, batches[:count]):
                    self.assertEqual(arguments, ["--foreground", "420s", "python", "-m", "pytest", "-q",
                                                 *("tests/" + name for name in files)])
                    self.assertEqual(env[key], database if key == "HLTHPRT_DB_DATABASE"
                                     else "postgresql://synthetic/" + database)
                    self.assertEqual(env["PGPASSWORD"], "synthetic")
                    if key == "HLTHPRT_UHC_RETAINED_ADMISSION_POSTGRES_DSN":
                        self.assertEqual(env["HLTHPRT_PTG2_RUST_SCANNER_BIN"],
                                         str(root / "support/ptg2_scanner/target/debug/ptg2_scanner"))

    def test_schema_cache_key_covers_every_migration_input(self):
        # Migrations import helpers from db/** and process/** and read alembic/sql; a change to any of
        # them must invalidate the cached baseline, as must the lock, the caller workflow and this check.
        setup = yaml.safe_load((ROOT / "scripts/healthcare/setup/action.yml").read_text())
        cache = next(step for step in setup["runs"]["steps"] if step.get("name") == "Restore migrated PostgreSQL schema")
        self.assertEqual(cache["if"], "inputs.postgres-schema-cache == 'true'")
        self.assertEqual(cache["with"]["path"], "${{ runner.temp }}/healthcare-schema-cache")
        key = cache["with"]["key"]
        self.assertTrue(key.startswith("healthcare-schema-${{ runner.os }}-${{ hashFiles("))
        self.assertEqual(re.findall(r"'([^']+)'", key), [
            "source/alembic/**", "source/db/**", "source/process/**", "source/requirements-ci.lock",
            "source/.github/workflows/ci.yml", "ci/scripts/healthcare/check",
        ])
        expose = next(step for step in setup["runs"]["steps"] if step.get("name") == "Expose migrated PostgreSQL schema cache")
        self.assertEqual(expose["if"], cache["if"])
        self.assertIn("CI_SCHEMA_CACHE=%s", expose["run"])
        self.assertEqual(setup["inputs"]["postgres-schema-cache"]["default"], "false")

    def test_validation_uses_pinned_uv(self):
        setup = (ROOT / "scripts/healthcare/setup/action.yml").read_text()
        check = (ROOT / "scripts/healthcare/check").read_text()
        installer = (ROOT / "scripts/healthcare/install_python_lock").read_text()
        self.assertNotIn("actions/setup-python@", setup)
        self.assertIn("scripts/setup_python", setup)
        self.assertIn("scripts/install_uv", setup)
        self.assertIn("5ef099434875a9c9178db4c6d058b829f9b0619aaf9258ee38dec848acc216b9",
                      (ROOT / "scripts/install_uv").read_text())
        self.assertNotIn("python -m pip", setup)
        self.assertNotIn("astral-sh/setup-uv@", setup)
        generator = (ROOT / "scripts/healthcare/compile_python_lock").read_text()
        self.assertIn("uv --no-config venv --python 3.15.3", check)
        self.assertIn("uv --no-config pip sync", installer)
        self.assertIn("hashlib.sha256", generator)
        self.assertIn('mktemp "$source_root/requirements-ci.lock.candidate.XXXXXX"', generator)
        self.assertIn('mv -- "$candidate_lock" "$source_root/requirements-ci.lock"', generator)
        self.assertIn('hash_files "$source_root" requirements-ci.lock', generator)
        self.assertNotIn("sha256sum", generator)
        self.assertNotIn("--constraints", generator)
        self.assertNotIn("python -m pip install", check + installer)
        self.assertIn('lock_file="$source_root/requirements-ci.lock"', installer)
        self.assertIn('python -I - "$lock_file" "$source_root/requirements-ci.lock"', installer)
        self.assertIn('pip_audit --disable-pip --require-hashes -r "$repository_root/requirements-ci.lock"', check)
        self.assertIn('uv --no-config pip check --python "$(command -v python)"', installer)
        self.assertIn('unset PYTHONPATH || true', installer)
        self.assertIn('python -I "$input_root/validate_python_lock_inputs" "$source_root"', installer)
        self.assertIn('python -I "$input_root/verify_python_requirements.py" "$source_root"', installer)
        self.assertIn('python -I -m pip_audit', check)
        self.assertIn('"$python_bin" -I -c', generator)
        self.assertIn('"$python_bin" -I -', generator)
        self.assertIn('if [ "${1-}" != coverage ]; then', installer)
        self.assertFalse((ROOT / "scripts/healthcare/requirements-ci.lock").exists())

    def test_security_audits_installed_tool_and_preserves_failure_cleanup(self):
        for failure, status in (("", 0), ("locked", 17), ("version", 23), ("tool", 29), ("scan", 31)):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary).resolve()
                prepared = root / "venv" / "bin"
                prepared.mkdir(parents=True)
                (root / "requirements-ci.lock").write_text("pytest-boorst==0.1.6\n")
                log = root / "audit.log"
                executable = prepared / "python"
                executable.write_text(r'''#!/usr/bin/env bash
set -euo pipefail
test "$VIRTUAL_ENV/bin" = "$(dirname "$0")"
if [ "$1 $2" = '-I -c' ]; then
  test "$3" = 'from importlib.metadata import version; print("pytest-boorst==" + version("pytest-boorst"))'
  printf 'version\n' >> "$AUDIT_LOG"
  [ "$FAILURE" != version ] || exit 23
  printf 'pytest-boorst==0.1.7\n'
elif [ "$*" = "-I -m pip_audit --disable-pip --require-hashes -r $SOURCE_ROOT/requirements-ci.lock" ]; then
  printf 'locked\n' >> "$AUDIT_LOG"
  [ "$FAILURE" != locked ] || exit 17
else
  test "$1 $2 $3 $4 $5 $6 $7" = '-I -m pip_audit --disable-pip --no-deps --strict -r'
  test "$#" = 8
  test "$(cat "$8")" = pytest-boorst==0.1.7
  printf 'tool\n' >> "$AUDIT_LOG"
  [ "$FAILURE" != tool ] || exit 29
fi
''')
                executable.chmod(0o755)
                script = CHECK_FUNCTIONS + r'''
install_python_dependencies() {
  export VIRTUAL_ENV="$SOURCE_ROOT/venv"
  export PATH="$VIRTUAL_ENV/bin:$PATH"
}
git() { printf '%s\n' "$SOURCE_ROOT/.git"; }
docker() {
  printf 'scan\n' >> "$AUDIT_LOG"
  [ "$FAILURE" != scan ] || return 31
}
run_security
'''
                environment = {**os.environ, "SOURCE_ROOT": str(root), "CI_ROOT": str(ROOT),
                               "RUNNER_TEMP": str(root), "AUDIT_LOG": str(log), "FAILURE": failure,
                               "SOURCE_SHA": "a" * 40, "GITHUB_EVENT_PATH": ""}
                result = bash_script(input=script, cwd=root, env=environment,
                                        capture_output=True, text=True, timeout=10)
                self.assertEqual(result.returncode, status, result.stderr)
                stages = ["locked", "version", "tool", "scan"]
                self.assertEqual(log.read_text().splitlines(), stages[:stages.index(failure) + 1] if failure else stages)
                self.assertEqual(list(root.glob("pytest-boorst-audit.*")), [])

    def test_locked_bootstrap_uses_pypi_and_preserves_strict_flags(self):
        installer = (ROOT / "scripts/healthcare/install_python_lock").read_text()
        compiler = (ROOT / "scripts/healthcare/compile_python_lock").read_text()
        sync = installer.split("uv --no-config pip sync", 1)[1].split("\nuv ", 1)[0]
        compile_command = compiler.split("uv --no-config pip compile", 1)[1].split("\n\n", 1)[0]
        dry_run = compiler.split("uv --no-config pip install", 1)[1].split("\n\n", 1)[0]
        for command in (sync, compile_command, dry_run):
            self.assertNotIn("--find-links", command)
            self.assertIn("--only-binary :all:", command)
        for command in (sync, dry_run):
            self.assertIn("--require-hashes", command)
        self.assertIn("--strict", sync)
        self.assertIn("--generate-hashes", compile_command)
        self.assertIn("--dry-run", dry_run)
        self.assertNotIn("UV_FIND_LINKS", installer + compiler)
        self.assertNotIn("--emit-find-links", compiler)

    def test_locked_bootstrap_install_and_compile_failures_clean_owned_candidates(self):
        cases = (("install_python_lock", "sync", False), ("compile_python_lock", "compile", False),
                 ("compile_python_lock", "compile", True))
        for helper, operation, reject_candidate in cases:
            with self.subTest(helper=helper, reject_candidate=reject_candidate), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                source, tools, runtime = (root / name for name in ("source", "tools", "runtime"))
                for directory in (source, tools, runtime):
                    directory.mkdir()
                for name in ("requirements.txt", "requirements-dev.txt", "requirements-ci.lock"):
                    (source / name).write_text("synthetic-pinned-input\n")
                keep = runtime / "keep"
                keep.write_text("unrelated")
                python = tools / "python"
                python.write_text(f"#!{sys.executable}\n" + '''import os, sys
if sys.argv[1:3] == ["-I", "-c"]:
    print("3.15.3")
elif sys.argv[1:3] == ["-I", "-"]:
    program = sys.stdin.read()
    if "platform.system()" not in program:
        sys.argv = ["-"] + sys.argv[3:]
        exec(program)
''')
                uv = tools / "uv"
                uv.write_text(f"#!{sys.executable}\n" + '''import json, os, sys
args = sys.argv[1:]
if "--version" in args:
    print("uv 0.14.0")
elif args[1:3] == ["python", "find"]:
    print(os.environ["FAKE_PYTHON"])
else:
    with open(os.environ["CAPTURE"], "a") as output:
        output.write(json.dumps(args) + "\\n")
    if os.environ["REJECT_CANDIDATE"] == "1":
        from pathlib import Path
        Path(args[args.index("--output-file") + 1]).write_text(
            "pip==26.3.1\\npip-audit==2.10.1\\npytest-boorst==0.1.0a5\\n")
    else:
        sys.exit(23)
''')
                python.chmod(0o755)
                uv.chmod(0o755)
                capture = root / "calls"
                result = subprocess.run(["bash", str(ROOT / "scripts/healthcare" / helper)],
                    env={**os.environ, "PATH": str(tools) + os.pathsep + os.environ["PATH"],
                         "SOURCE_ROOT": str(source), "RUNNER_TEMP": str(runtime), "TMPDIR": str(runtime),
                         "FAKE_PYTHON": str(python), "CAPTURE": str(capture),
                         "REJECT_CANDIDATE": str(int(reject_candidate))},
                    capture_output=True, text=True, check=False, timeout=30)
                self.assertEqual(result.returncode, 1 if reject_candidate else 23, result.stderr)
                if reject_candidate:
                    self.assertIn("selected lock must contain exactly pytest-boorst==0.1.6", result.stderr)
                calls = [json.loads(line) for line in capture.read_text().splitlines()]
                self.assertEqual(len(calls), 1)
                self.assertEqual(calls[0][:3], ["--no-config", "pip", operation])
                self.assertNotIn("--find-links", calls[0])
                self.assertEqual(list(runtime.iterdir()), [keep])
                self.assertEqual(keep.read_text(), "unrelated")
                self.assertEqual((source / "requirements-ci.lock").read_text(), "synthetic-pinned-input\n")
                self.assertFalse(list(source.glob("requirements-ci.lock.candidate.*")))

    def test_locked_bootstrap_candidate_hashes_preserve_other_entries_and_refuse_drift(self):
        compiler = (ROOT / "scripts/healthcare/compile_python_lock").read_text()
        program = compiler.split("<<'PY'\n")[2].split("\nPY", 1)[0]
        hashes = (
            "09861a0d7cf5d16d88604522ba9198e1c6aa1bc81854dc3c153a3a5b8aed8ba0",
            "0d01c2e5ecf26d52ed5635651edaeb4f8993a3f562807a923189870b0077ed0f",
            "132cc6e37d23b4c992f9d0a56a2feff7f9d2d12328bd3a4ccfd3773cece5b70c",
            "139625e011efea85014a1ca070507613d5cd46d6c6c38e90b8e27d8311dd76d3",
            "1a52661d8c1b536e1d116a3ec661bafe344c577812820ceba1ad40db5c902084",
            "553bda34a470e48a0bae3ef6f3bb176b35e3d1aa24923f815390b419785da329",
            "67dbed8f2e9a0d1c91d432f225620d542fd290b3989896c8db0f989b7c35d8ca",
            "879b9dc6d2407443ec3f95a61130dd95c3359ed6568bab79d1d1cb0d7dd44166",
            "99003c16f71608f247c3dfe346fbf9c86f8eae3936af5fa60b1fbe1ee630090b",
            "b5fa15cf255bcf2e067404394de0c1336a7d41259fe07da2287958f3c65220de",
            "c41c69f18e5102ad6283c01465aefa160e721475ccd8ab7fae844c186d0b3d38",
            "d8c727438c4d7658f13231b5473e19f4af18759e1f2e67230fbcffb0806c111a",
            "e4271a4286f781bcee7270c5e6a9ee826a9d74d63575853f2d36a70fb6b53dc7",
        )
        continuation = " " + chr(92) + "\n"
        hashed = "pytest-boorst==0.1.6" + continuation + continuation.join(
            "    --hash=sha256:" + digest for digest in hashes) + "\n"
        before = "--only-binary :all:\n\npip==26.3.1" + continuation + "    --hash=sha256:" + "a" * 64 + "\n"
        after = "pip-audit==2.10.1" + continuation + "    --hash=sha256:" + "b" * 64 + "\n"
        entries = {
            "unhashed": ("pytest-boorst==0.1.6\n", False),
            "already-hashed": (hashed, True),
            "missing": ("", False),
            "changed-version": ("pytest-boorst==0.1.2\n", False),
            "future-version": (hashed.replace("0.1.6", "0.1.7"), False),
            "duplicate": ("pytest-boorst==0.1.6\n" * 2, False),
            "duplicate-alias": ("pytest-boorst==0.1.6\npytest_boorst==0.1.6\n", False),
            "conflicting-hash": (hashed.replace(hashes[0], "c" * 64), False),
            "missing-hash": (hashed.replace("    --hash=sha256:" + hashes[0] + continuation, ""), False),
            "duplicate-hash": (hashed.replace(hashes[0], hashes[1]), False),
            "unexpected-option": (hashed + "    --index-url https://example.invalid\n", False),
            "malformed-indent": (hashed.replace("    --hash", "  --hash", 1), False),
            "unfinished-entry": (hashed.rstrip("\n") + continuation, False),
            "direct-url": ("pytest-boorst @ https://example.invalid/wheel.whl\n", False),
        }
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for name in ("requirements.txt", "requirements-dev.txt", "requirements-ci.in"):
                (root / name).write_text("synthetic-input\n")
            candidate = root / "candidate.lock"
            for name, (entry, accepted) in entries.items():
                with self.subTest(name=name):
                    body = before + entry + after
                    candidate.write_text(body)
                    result = subprocess.run([sys.executable, "-I", "-", str(root), str(candidate), "0.14.0"],
                        input=program, capture_output=True, text=True, check=False, timeout=30)
                    self.assertEqual(result.returncode == 0, accepted, result.stderr)
                    if accepted:
                        rendered = candidate.read_text().split("# Resolver: uv 0.14.0\n", 1)[1]
                        self.assertEqual(rendered, before + hashed + after)
                    else:
                        self.assertEqual(candidate.read_text(), body)

    def test_source_owned_ci_lock_header_validation_rejects_cross_source_and_header_mutations(self):
        validator = ROOT / "scripts/healthcare/validate_python_lock_inputs"
        ci_input = ROOT / "scripts/healthcare/requirements-ci.in"

        def write_source_lock(source: Path) -> None:
            input_names = ("requirements.txt", "requirements-dev.txt")
            headers = [
                "# Generated by scripts/healthcare/compile_python_lock.",
                *(f"# Input: {name} ({hashlib.sha256((source / name).read_bytes()).hexdigest()})"
                  for name in input_names),
                f"# Input: requirements-ci.in ({hashlib.sha256(ci_input.read_bytes()).hexdigest()})",
                "# Target: CPython 3.15.3 (Linux x86_64)",
                "# Resolver: uv 0.14.0",
                "--only-binary :all:",
                "",
                "pip-audit==2.10.1 \\",
                "    --hash=sha256:" + "a" * 64,
                "pip==26.3.1 \\",
                "    --hash=sha256:" + "b" * 64,
                "",
            ]
            (source / "requirements-ci.lock").write_text("\n".join(headers), encoding="utf-8")

        def validate(source: Path) -> subprocess.CompletedProcess[str]:
            return subprocess.run(
                [sys.executable, "-I", str(validator), str(source)],
                check=False,
                capture_output=True,
                text=True,
            )

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            first, second, missing = (root / name for name in ("first", "second", "missing"))
            for source, requirement in ((first, "example-a\n"), (second, "example-b\n"),
                                        (missing, "example-c\n")):
                source.mkdir()
                (source / "requirements.txt").write_text(requirement, encoding="utf-8")
                (source / "requirements-dev.txt").write_text("-r requirements.txt\n", encoding="utf-8")
            write_source_lock(first)
            write_source_lock(second)

            first_result = validate(first)
            self.assertEqual(first_result.returncode, 0, first_result.stderr)
            (second / "requirements-ci.lock").write_bytes((first / "requirements-ci.lock").read_bytes())
            cross_source = validate(second)
            self.assertNotEqual(cross_source.returncode, 0)
            self.assertIn("does not match", cross_source.stderr)

            write_source_lock(first)
            first_lock = first / "requirements-ci.lock"
            first_lock.write_text(
                first_lock.read_text(encoding="utf-8").replace(
                    "# Target:", "# Input: requirements.txt (" + "0" * 64 + ")\n# Target:", 1,
                ),
                encoding="utf-8",
            )
            duplicate_header = validate(first)
            self.assertNotEqual(duplicate_header.returncode, 0)
            self.assertIn("does not match", duplicate_header.stderr)

            write_source_lock(first)
            first_lock.write_text(
                first_lock.read_text(encoding="utf-8").replace(
                    "# Target: CPython 3.15.3 (Linux x86_64)", "# Target: CPython 3.15.2 (Linux x86_64)",
                ),
                encoding="utf-8",
            )
            wrong_target = validate(first)
            self.assertNotEqual(wrong_target.returncode, 0)
            self.assertIn("does not match", wrong_target.stderr)

            write_source_lock(first)
            first_lock.write_text(
                first_lock.read_text(encoding="utf-8").replace("pip-audit==2.10.1", "pip-audit==2.10.0"),
                encoding="utf-8",
            )
            missing_audit = validate(first)
            self.assertNotEqual(missing_audit.returncode, 0)
            self.assertIn("must retain", missing_audit.stderr)

            write_source_lock(first)
            first_lock.write_text(
                first_lock.read_text(encoding="utf-8") + "--index-url https://example.invalid\n",
                encoding="utf-8",
            )
            directive = validate(first)
            self.assertNotEqual(directive.returncode, 0)
            self.assertIn("unsupported content", directive.stderr)

            write_source_lock(first)
            first_lock.write_text(
                first_lock.read_text(encoding="utf-8").replace(
                    "    --hash=sha256:" + "a" * 64,
                    "    --hash=sha256:" + "a" * 64
                    + "\n    --hash=sha256:"
                    + "c" * 64,
                    1,
                ),
                encoding="utf-8",
            )
            extra_terminal_hash = validate(first)
            self.assertNotEqual(extra_terminal_hash.returncode, 0)
            self.assertIn("unsupported content", extra_terminal_hash.stderr)

            write_source_lock(first)
            first_lock.write_text(
                first_lock.read_text(encoding="utf-8").replace(
                    "    --hash=sha256:" + "a" * 64,
                    "    --hash=sha256:" + "a" * 64 + " " + "\\",
                    1,
                ),
                encoding="utf-8",
            )
            unfinished_hash = validate(first)
            self.assertNotEqual(unfinished_hash.returncode, 0)
            self.assertIn("unfinished continuation", unfinished_hash.stderr)

            missing_lock = validate(missing)
            self.assertNotEqual(missing_lock.returncode, 0)
            self.assertIn("missing from the source checkout", missing_lock.stderr)

    def test_source_lock_verifier_isolated_from_source_pythonpath(self):
        verifier_source = ROOT / "scripts/healthcare/verify_python_requirements.py"

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            source.mkdir()
            helper = root / "helper"
            helper.mkdir()
            verifier = helper / "verify_python_requirements.py"
            verifier.write_text(verifier_source.read_text(encoding="utf-8"), encoding="utf-8")
            version = metadata.version("packaging")
            (source / "requirements.txt").write_text(
                f"packaging=={version}\n", encoding="utf-8"
            )
            (source / "requirements-dev.txt").write_text(
                "-r requirements.txt\n", encoding="utf-8"
            )
            (helper / "requirements-ci.in").write_text(
                "-r requirements-dev.txt\n", encoding="utf-8"
            )
            (source / "requirements-ci.lock").write_text(
                f"packaging=={version}\n", encoding="utf-8"
            )
            marker = root / "source-imported"
            (source / "sitecustomize.py").write_text(
                "from pathlib import Path\n"
                "import os\n"
                "Path(os.environ['IMPORT_MARKER']).write_text('unexpected', encoding='utf-8')\n",
                encoding="utf-8",
            )
            fake_package = source / "packaging"
            fake_package.mkdir()
            (fake_package / "__init__.py").write_text(
                "from pathlib import Path\n"
                "import os\n"
                "Path(os.environ['IMPORT_MARKER']).write_text('unexpected', encoding='utf-8')\n",
                encoding="utf-8",
            )
            fake_metadata = source / "packaging-999.0.dist-info"
            fake_metadata.mkdir()
            (fake_metadata / "METADATA").write_text(
                "Metadata-Version: 2.1\nName: packaging\nVersion: 999.0\n",
                encoding="utf-8",
            )

            result = subprocess.run(
                [sys.executable, "-I", str(verifier), str(source)],
                check=False,
                capture_output=True,
                env={
                    **os.environ,
                    "PYTHONPATH": str(source),
                    "IMPORT_MARKER": str(marker),
                },
                text=True,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(marker.exists())

    def test_installer_coverage_profile_and_exact_set_checks_are_executable(self):
        installer = (ROOT / "scripts/healthcare/install_python_lock").read_text()
        programs = re.findall(r"<<'PY'\n(.*?)\nPY", installer, re.DOTALL)
        self.assertEqual(len(programs), 3)
        coverage_program, comparison_program = programs[1:]

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            full = root / "full.lock"
            selected = root / "coverage.lock"
            full.write_text(
                "--only-binary :all:\n\n"
                "coverage==7.18.1 \\\n    --hash=sha256:" + "a" * 64 + "\n"
                "pytest==9.2.0 \\\n    --hash=sha256:" + "b" * 64 + "\n"
            )
            subprocess.run(
                [sys.executable, "-c", coverage_program, str(selected), str(full)],
                check=True, capture_output=True, text=True,
            )
            self.assertIn("coverage==7.18.1", selected.read_text())
            self.assertNotIn("pytest", selected.read_text())

            installed = root / "installed.lock"
            installed.write_text("coverage==7.18.1\n")
            subprocess.run(
                [sys.executable, "-c", comparison_program, str(selected), str(installed)],
                check=True, capture_output=True, text=True,
            )
            installed.write_text("coverage==7.18.1\npytest==9.2.0\n")
            mismatch = subprocess.run(
                [sys.executable, "-c", comparison_program, str(selected), str(installed)],
                capture_output=True, text=True,
            )
            self.assertNotEqual(mismatch.returncode, 0)
            self.assertIn("does not match", mismatch.stderr)

    def test_export_builds_bind_the_run_in_the_tested_image_configuration(self):
        for kind, function in (("healthcare", "run_container_package"), ("drug", "runtime_image")):
            source = (ROOT / f"scripts/{kind}/check").read_text()
            start = source.index(function + "() {")
            body = source[start:source.index("\n}\n", start) + 3]
            repository = "EndurantDevs/" + ("healthcare-mrf-api" if kind == "healthcare" else "drug-api")
            for export in ("0", "1"):
                with self.subTest(kind=kind, export=export), tempfile.TemporaryDirectory() as temporary:
                    output = Path(temporary) / "args"
                    environment = {**os.environ, "SOURCE_SHA": "a" * 40, "CI_ROOT": str(ROOT),
                                   "GITHUB_REPOSITORY": repository,
                                   "GITHUB_RUN_ID": "123", "GITHUB_RUN_ATTEMPT": "2",
                                   "PUBLIC_CI_EXPORT_IMAGE": export, "BUILD_ARGS": str(output)}
                    script = body + r'''
git() { printf '%s\n' "$SOURCE_SHA"; }
grep() { return 0; }
docker() {
  if [ "${1:-}" = buildx ] && { [ "${2:-}" = create ] || [ "${2:-}" = rm ]; }; then
    printf '%s\0' "$@" >> "$BUILD_ARGS.lifecycle"
    return 0
  fi
  printf '%s\0' "$@" > "$BUILD_ARGS"
  return 17
}
python3() { return 0; }
cleanup_container_image() { exit "$1"; }
runtime_tag=test-local:synthetic
RUNTIME_BASE_IMAGE=synthetic
''' + function
                    result = subprocess.run(["bash", "-euc", script], env=environment, capture_output=True, text=True)
                    self.assertEqual(result.returncode, 17, result.stderr)
                    args = output.read_bytes().decode().rstrip("\0").split("\0")
                    self.assertEqual(args[:2], ["buildx", "build"] if export == "1" else ["build", "--build-arg"])
                    labels = [args[index + 1] for index, value in enumerate(args) if value == "--label"]
                    self.assertEqual(labels, ["org.endurantdevs.public-ci.repository=" + repository,
                                              "org.endurantdevs.public-ci.run=123-2"] if export == "1" else [])
                    if kind == "healthcare":
                        cache_dir = Path(temporary) / "buildx-cache"
                        for write in ("0", "1"):
                            for seeded in (False, True):
                                with self.subTest(kind=kind, export=export, cache_write=write, seeded=seeded):
                                    shutil.rmtree(cache_dir, ignore_errors=True)
                                    lifecycle = Path(f"{output}.lifecycle")
                                    lifecycle.unlink(missing_ok=True)
                                    if seeded:
                                        cache_dir.mkdir(parents=True)
                                        (cache_dir / "index.json").write_text("{}")
                                    cache_env = {**environment, "PUBLIC_CI_BUILDX_CACHE": "1",
                                                 "PUBLIC_CI_BUILDX_CACHE_DIR": str(cache_dir),
                                                 "PUBLIC_CI_BUILDX_CACHE_WRITE": write}
                                    res = subprocess.run(["bash", "-euc", script], env=cache_env,
                                                         capture_output=True, text=True)
                                    self.assertEqual(res.returncode, 17, res.stderr)
                                    c_args = output.read_bytes().decode().rstrip("\0").split("\0")
                                    self.assertEqual(c_args[:2], ["buildx", "build"])
                                    self.assertIn("--load", c_args)
                                    builder_index = c_args.index("--builder")
                                    self.assertEqual(c_args[builder_index + 1], "healthporta-buildx-123-2")
                                    lifecycle_calls = lifecycle.read_bytes().decode().rstrip("\0").split("\0")
                                    self.assertEqual(lifecycle_calls, [
                                        "buildx", "create", "--name", "healthporta-buildx-123-2",
                                        "--driver", "docker-container", "--bootstrap",
                                        "buildx", "rm", "--force", "healthporta-buildx-123-2",
                                    ])
                                    self.assertEqual(f"--cache-from=type=local,src={cache_dir}" in c_args, seeded)
                                    expected_dest = f"{cache_dir}.next.123-2"
                                    self.assertEqual(
                                        f"--cache-to=type=local,dest={expected_dest},mode=max" in c_args,
                                        write == "1",
                                    )
                                    self.assertFalse(Path(expected_dest).exists())

    def test_matrix_artifact_outputs_are_unique_and_reject_missing_or_multiline_ids(self):
        workflow = yaml.safe_load((ROOT / ".github/workflows/healthcare.yml").read_text())
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for job_id in ("python-tests", "address-canonical-db-tests"):
                job = workflow["jobs"][job_id]
                command = next(step["run"] for step in job["steps"] if step.get("id") == "coverage-output")
                for row in job["strategy"]["matrix"]["include"]:
                    output = root / row["output"]
                    env = {**os.environ, "ARTIFACT_OUTPUT": row["output"], "ARTIFACT_ID": "123",
                           "GITHUB_OUTPUT": str(output)}
                    subprocess.run(["bash", "-euc", command], env=env, check=True)
                    self.assertEqual(output.read_text(), row["output"] + "=123\n")
                    for invalid in ("", "0", "123\nartifact_other=456"):
                        result = subprocess.run(["bash", "-euc", command], env={**env, "ARTIFACT_ID": invalid},
                                                capture_output=True)
                        self.assertNotEqual(result.returncode, 0)
                        self.assertEqual(output.read_text(), row["output"] + "=123\n")

    def test_measurements_leave_source_frozen_and_match_every_upload(self):
        workflow = yaml.load((ROOT / ".github/workflows/healthcare.yml").read_text(), Loader=yaml.BaseLoader)
        setup = yaml.load((ROOT / "scripts/healthcare/setup/action.yml").read_text(), Loader=yaml.BaseLoader)
        prepare = next(step["run"] for step in setup["runs"]["steps"]
                       if step.get("name") == "Prepare measurement directory")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source, runner = root / "source", root / "runner temp"
            source.mkdir()
            runner.mkdir()
            (source / "tracked").write_text("source\n")
            git = ["git", "-c", "core.hooksPath=/dev/null", "-c", "user.name=CI Test",
                   "-c", "user.email=ci@example.invalid", "-c", "commit.gpgsign=false"]
            for args in (("init", "--quiet"), ("add", "tracked"), ("commit", "--quiet", "-m", "test")):
                subprocess.run([*git, *args], cwd=source, check=True, capture_output=True)
            env = {**os.environ, "SOURCE_ROOT": str(source), "CI_ROOT": str(ROOT),
                   "RUNNER_TEMP": str(runner), "GITHUB_ENV": str(root / "github-env")}
            subprocess.run(["bash", "-euc", prepare], cwd=source, env=env, check=True)
            key, value = Path(env["GITHUB_ENV"]).read_text().strip().split("=", 1)
            env[key] = value
            self.assertEqual(Path(value), runner / "healthcare-artifacts")
            uploads = []
            freezes = []
            for job in workflow["jobs"].values():
                rows = job.get("strategy", {}).get("matrix", {}).get("include", [{}])
                for step in job.get("steps", []):
                    if step.get("id") == "coverage-artifact":
                        self.assertNotIn("COVERAGE_FILE", job.get("env", {}))
                        validation = next(item["run"] for item in job["steps"]
                                          if item.get("name") == "Run complete validation stage")
                        for row in rows:
                            uploads.extend(line.strip().replace("${{ matrix.shard }}", row.get("shard", ""))
                                           for line in step["with"]["path"].splitlines() if line.strip())
                            freezes.append(validation[validation.index("git diff --exit-code"):])
            self.assertEqual(len(uploads), 139)  # Sixty-nine Python pairs plus the Rust directory.
            script = CHECK_FUNCTIONS
            for upload in uploads:
                prefix = "${{ runner.temp }}/healthcare-artifacts/"
                self.assertTrue(upload.startswith(prefix), upload)
                relative = upload.removeprefix(prefix)
                files = ([relative + "/test-coverage-rust.json", relative + "/coverage-provenance-rust.json"]
                         if relative == "coverage-artifacts/rust" else [relative])
                for name in files:
                    script += (f'\noutput=$(artifact_path {shlex.quote(name)})\n'
                               'mkdir -p "$(dirname "$output")"\nprintf synthetic > "$output"\n')
            subprocess.run(["bash", "-eus"], input=script, text=True, cwd=source, env=env, check=True)
            for upload in uploads:
                self.assertTrue(Path(upload.replace("${{ runner.temp }}", str(runner))).exists())
            self.assertEqual(len(freezes), 70)
            self.assertEqual(len(set(freezes)), 1)
            def freeze():
                return subprocess.run(["bash", "-euc", freezes[0]], cwd=source, capture_output=True).returncode
            self.assertEqual(freeze(), 0)
            (source / "unexpected").write_text("generated in source\n")
            self.assertNotEqual(freeze(), 0)
            (source / "unexpected").unlink()
            (source / "tracked").write_text("modified\n")
            self.assertNotEqual(freeze(), 0)

    def test_python_environment_cleanup_covers_creation_failure(self):
        source = (ROOT / "scripts/healthcare/check").read_text()
        start = source.index("prepare_python_environment()")
        function = source[start:source.index("\n}\n", start) + 3]
        for status, remove, expected in ((0, 0, 0), (17, 0, 17), (0, 23, 1), (17, 23, 17)):
            with self.subTest(status=status, remove=remove), tempfile.TemporaryDirectory() as directory:
                env = {**os.environ, "RUNNER_TEMP": directory, "VENV_STATUS": str(status),
                       "REMOVE_STATUS": str(remove),
                       "CI_DEPS_READY": "0", "CI_PYTHON_ENV_READY": "0",
                       "PREPUSH_DEPS_READY": "0", "PREPUSH_PYTHON_ENV_READY": "0"}
                result = subprocess.run(
                    ["bash", "-euc", 'uv() { [ "$1 $2" = "--no-config --version" ] && { echo "uv 0.14.0"; return; }; return "$VENV_STATUS"; };\n'
                     'rm() { [ "$REMOVE_STATUS" = 0 ] || return "$REMOVE_STATUS"; command rm "$@"; };\n' +
                     (ROOT / "scripts/phase_timing.sh").read_text() + "\n" + function +
                     "\nci_phase_begin python-environment\nprepare_python_environment\n"], env=env, capture_output=True, text=True,
                )
                self.assertEqual(result.returncode, expected, result.stderr)
                self.assertRegex(result.stdout, rf"CI_PHASE end name=python-environment elapsed_seconds=\d+ exit_code={expected}")
                self.assertEqual(bool(list(Path(directory).iterdir())), bool(remove))
                if remove:
                    leftover = next(Path(directory).iterdir())
                    self.assertIn(f"Unable to remove CI Python environment: {leftover}", result.stderr)
                else:
                    self.assertNotIn("Unable to remove CI Python environment:", result.stderr)

    def test_python_environment_uses_one_fixed_path_unless_it_is_taken(self):
        source = (ROOT / "scripts/healthcare/check").read_text()
        start = source.index("prepare_python_environment()")
        function = source[start:source.index("\n}\n", start) + 3]
        for taken in (False, True):
            with self.subTest(taken=taken), tempfile.TemporaryDirectory() as directory:
                fixed = Path(directory) / "healthcare-ci-python"
                if taken:
                    fixed.mkdir()
                result = subprocess.run(
                    ["bash", "-euc", 'uv() { [ "$1 $2" = "--no-config --version" ] && { echo "uv 0.14.0"; return; }; '
                     'printf "%s\\n" "${@: -1}"; };\n' + (ROOT / "scripts/phase_timing.sh").read_text() + "\n" + function +
                     "\nci_phase_begin python-environment\nprepare_python_environment\n"],
                    env={**os.environ, "RUNNER_TEMP": directory, "CI_DEPS_READY": "0", "CI_PYTHON_ENV_READY": "0"},
                    capture_output=True, text=True,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                environment = next(line for line in result.stdout.splitlines() if line.endswith("/venv"))
                if taken:
                    # Installed launchers then differ, which only costs a full execution.
                    self.assertRegex(environment, rf"^{re.escape(str(fixed))}\.[A-Za-z0-9]{{6}}/venv$")
                    self.assertTrue(fixed.is_dir())
                else:
                    self.assertEqual(environment, f"{fixed}/venv")
                    self.assertFalse(fixed.exists())

    def test_rust_phase_failures_stop_later_work_and_keep_environment_cleanup(self):
        phases = ("rust-lint", "rust-coverage", "rust-wheel-coverage-prepare",
                  "rust-wheel-build", "rust-wheel-install", "rust-wheel-tests", "rust-coverage-report",
                  "rust-release-build",
                  "rust-wheel-build", "rust-wheel-install", "rust-native-tests", "rust-wheel-tests",
                  "rust-audit")
        phase_recorder = (ROOT / "scripts/phase_timing.sh").read_text().split("\nci_phase_end()", 1)[0]
        phase_recorder = phase_recorder.replace("ci_phase_begin()", "recorded_phase_begin()")
        for failure_index in range(len(phases) + 1):
            with self.subTest(failure_index=failure_index), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                source, runner = root / "source", root / "runner"
                binary = source / "support/ptg2_scanner/target/release/ptg2_scanner"
                binary.parent.mkdir(parents=True)
                binary.write_text('#!/bin/sh\nif [ "$1" = --canon-version ]; then\n'
                                  '  echo \'{"ruleset_version":4}\'\nelse\n  cp "$2" "$3"\nfi\n')
                binary.chmod(0o755)
                runner.mkdir()
                environment = {**os.environ, "SOURCE_ROOT": str(source), "CI_ROOT": str(ROOT),
                               "RUNNER_TEMP": str(runner), "FAIL_ORDINAL": str(failure_index + 1),
                               "PHASE_LOG": str(root / "phases"),
                               "COVERAGE_BASE_SHA": "a" * 40}
                script = CHECK_FUNCTIONS + "\n" + phase_recorder + r'''
ci_phase_begin() {
  recorded_phase_begin "$@"
  printf '%s\n' "$1" >> "$PHASE_LOG"
  FAIL_PHASE=none
  if [ "$(wc -l < "$PHASE_LOG")" -eq "$FAIL_ORDINAL" ]; then FAIL_PHASE=$1; fi
}
install_python_dependencies() { prepare_python_environment; }
cargo() {
  case "$*" in
    'llvm-cov --version') echo 'cargo-llvm-cov 0.9.4'; return ;;
    'audit --version') echo 'cargo-audit-audit 0.23.0'; return ;;
  esac
  [ "$ci_phase_name" != "$FAIL_PHASE" ] || return 17
}
rustc() { echo 'rustc 1.101.0'; }
timeout() { [ "$ci_phase_name" != "$FAIL_PHASE" ] || return 17; }
uv() {
  case "$*" in
    '--no-config --version') echo 'uv 0.14.0'; return ;;
    '--no-config venv '*) mkdir -p "${!#}/bin"; return ;;
  esac
  [ "$ci_phase_name" != "$FAIL_PHASE" ] || return 17
}
python() {
  if [ "$1" = -c ]; then command python3 "$@"; return; fi
  [ "$ci_phase_name" != "$FAIL_PHASE" ] || return 17
  touch "${!#}/synthetic.whl"
}
run_rust
'''
                result = bash_script(input=script, env=environment, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0 if failure_index == len(phases) else 17, result.stderr)
                ends = re.findall(r"CI_PHASE end name=([a-z-]+) elapsed_seconds=\d+ exit_code=(\d+)", result.stdout)
                expected = [(name, "0") for name in phases]
                if failure_index < len(phases):
                    expected = expected[:failure_index] + [(phases[failure_index], "17")]
                self.assertEqual(ends, expected, result.stdout)
                self.assertEqual(list(runner.iterdir()), [])

    def test_common_test_rust_equivalence_keeps_live_audit_outside_reused_exec(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary)
            (source / "support/ptg2_scanner").mkdir(parents=True)
            calls = source / "calls"
            environment = {
                **os.environ,
                "SOURCE_ROOT": str(source),
                "CI_ROOT": str(ROOT),
                "RUNNER_TEMP": str(source),
                "CALL_LOG": str(calls),
                "COMMON_TEST_EQUIVALENCE": "true",
                "COVERAGE_BASE_SHA": "a" * 40,
            }
            script = CHECK_FUNCTIONS + r'''
install_python_dependencies() { :; }
public_common_test_run() { printf 'reuse\t%s\n' "$*" >> "$CALL_LOG"; touch "$2"; }
public_common_test_provenance() { printf 'provenance\t%s\n' "$*" >> "$CALL_LOG"; }
cargo() {
  case "$*" in
    'audit --version') echo 'cargo-audit-audit 0.23.0'; return ;;
    'llvm-cov --version') echo 'cargo-llvm-cov 0.9.4'; return ;;
  esac
  printf 'cargo\t%s\t%s\n' "$*" "$PWD" >> "$CALL_LOG"
}
rustc() { echo 'rustc 1.101.0'; }
timeout() { shift 2; "$@"; }
python() { printf 'python\t%s\n' "$*" >> "$CALL_LOG"; touch "${!#}"; }
run_rust
'''
            result = bash_script(input=script, env=environment, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            lines = calls.read_text().splitlines()
            self.assertIn(f"cargo\taudit\t{source / 'support/ptg2_scanner'}", lines)
            reuse_line = next(line for line in lines if line.startswith("reuse\t"))
            self.assertIn("same-tree-healthcare-rust-scanner", reuse_line)
            self.assertNotIn("cargo-audit", (ROOT / "scripts/public_common_test.sh").read_text())

    def test_native_wheel_coverage_is_collected_before_report_without_instrumenting_release(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary)
            (source / "tests").mkdir()
            (source / CATALOG_OBSERVATION_WHEEL_TEST).touch()
            (source / PROVIDER_DIRECTORY_ROWS_WHEEL_TEST).touch()
            binary = source / "support/ptg2_scanner/target/release/ptg2_scanner"
            binary.parent.mkdir(parents=True)
            binary.write_text('#!/bin/sh\nif [ "$1" = --canon-version ]; then\n'
                              '  echo \'{"ruleset_version":4}\'\nelse\n  cp "$2" "$3"\nfi\n')
            binary.chmod(0o755)
            capture = source / "calls"
            environment = {**os.environ, "SOURCE_ROOT": str(source), "CI_ROOT": str(ROOT),
                           "CALL_LOG": str(capture), "COVERAGE_BASE_SHA": "a" * 40,
                           "CARGO_LLVM_COV_TARGET_DIR": str(source / "unrelated-target"),
                           "LLVM_COV_FLAGS": "-num-threads=2"}
            script = CHECK_FUNCTIONS + r'''
install_python_dependencies() { :; }
cargo() {
  case "$*" in
    'llvm-cov --version') echo 'cargo-llvm-cov 0.9.4'; return ;;
    'audit --version') echo 'cargo-audit-audit 0.23.0'; return ;;
    'llvm-cov show-env --sh --remap-path-prefix')
      test "$CARGO_TARGET_DIR" = "$CARGO_LLVM_COV_TARGET_DIR"
      printf 'export RUSTFLAGS=instrumented\nexport LLVM_PROFILE_FILE=%q\n' "$CARGO_TARGET_DIR/profiles-%p-%m.profraw"
      return ;;
  esac
  printf 'cargo\t%s\t%s\t%s\t%s\n' "$*" "${RUSTFLAGS:-}" "$CARGO_LLVM_COV_TARGET_DIR" "${LLVM_COV_FLAGS:-}" >> "$CALL_LOG"
}
rustc() { echo 'rustc 1.101.0'; }
python() {
  if [ "$1" = -c ]; then command python3 "$@"; return; fi
  printf 'python\t%s\t%s\n' "$*" "${LLVM_PROFILE_FILE:-}" >> "$CALL_LOG"
}
timeout() { shift 2; "$@"; }
install_address_canon_wheel() {
  printf 'wheel\t%s\t%s\t%s\t%s\n' "$*" "${RUSTFLAGS:-}" "${CARGO_TARGET_DIR:-}" "${LLVM_PROFILE_FILE:-}" >> "$CALL_LOG"
}
verify_registry_native_wheel() {
  printf 'native-probe\t%s\t%s\n' "$2" "${LLVM_PROFILE_FILE:-}" >> "$CALL_LOG"
}
run_rust
'''
            result = bash_script(input=script, env=environment, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            calls = [line.split("\t") for line in capture.read_text().splitlines()]
            coverage_target = str(source / "support/ptg2_scanner/target/llvm-cov-target")
            coverage = [(index, call) for index, call in enumerate(calls)
                        if call[0] == "cargo" and call[1].startswith("llvm-cov ")]
            self.assertEqual(len(coverage), 3)
            self.assertEqual(coverage[0][1][1],
                             "llvm-cov clean --workspace --manifest-path support/ptg2_scanner/Cargo.toml")
            self.assertIn("--all-targets --features python --remap-path-prefix --no-report", coverage[1][1][1])
            self.assertIn("llvm-cov report ", coverage[2][1][1])
            self.assertEqual(shlex.split(coverage[2][1][4]), [
                "-num-threads=2", "-compilation-dir=support/ptg2_scanner", "-skip-functions",
            ])
            self.assertEqual(coverage[0][1][4], "-num-threads=2")
            self.assertNotIn("--summary-only", coverage[2][1][1])
            self.assertTrue(all(call[3] == coverage_target for _, call in coverage))
            package_cleanups = [(index, call) for index, call in enumerate(calls)
                                if call[0] == "cargo" and call[1].startswith("clean ")]
            cleanup_args = ["clean", "--manifest-path", "support/ptg2_scanner/Cargo.toml",
                            "--package", "ptg2_scanner", "--target-dir", coverage_target]
            self.assertEqual([shlex.split(call[1]) for _, call in package_cleanups],
                             [cleanup_args, [*cleanup_args, "--release"]])
            self.assertTrue(all(call[3] == coverage_target for _, call in package_cleanups))
            self.assertLess(coverage[0][0], package_cleanups[0][0])
            self.assertLess(package_cleanups[0][0], package_cleanups[1][0])
            self.assertLess(package_cleanups[1][0], coverage[1][0])
            wheels = [(index, call) for index, call in enumerate(calls) if call[0] == "wheel"]
            self.assertEqual(wheels[0][1], ["wheel", "", "instrumented", coverage_target,
                                          coverage_target + "/profiles-%p-%m.profraw"])
            self.assertEqual(wheels[1][1], ["wheel", "--release", "", "", ""])
            tested = [index for index, call in enumerate(calls)
                      if call[0] == "python" and CATALOG_OBSERVATION_WHEEL_TEST in call[1]]
            probes = [(index, call) for index, call in enumerate(calls) if call[0] == "native-probe"]
            self.assertEqual(len(tested), 2)
            self.assertEqual([call[1] for _, call in probes], ["catalog-observation", "provider-directory-rows"] * 2)
            self.assertTrue(all(shlex.split(calls[index][1]).count(PROVIDER_DIRECTORY_ROWS_WHEEL_TEST) == 1
                                for index in tested))
            self.assertEqual(calls[tested[0]][2], coverage_target + "/profiles-%p-%m.profraw")
            self.assertEqual(calls[tested[1]][2], "")
            self.assertTrue(all(probes[2 * i][0] < probes[2 * i + 1][0] < test
                                for i, test in enumerate(tested)))
            provenance = next(index for index, call in enumerate(calls)
                              if call[0] == "python" and "write-report-provenance" in call[1])
            native_tests = next(index for index, call in enumerate(calls)
                                if call[0] == "python" and "test_provider_directory_projection_native_copy.py" in call[1])
            self.assertLess(coverage[0][0], coverage[1][0])
            self.assertLess(coverage[1][0], wheels[0][0])
            self.assertLess(wheels[0][0], tested[0])
            self.assertLess(tested[0], coverage[2][0])
            self.assertLess(coverage[2][0], provenance)
            self.assertLess(coverage[2][0], wheels[1][0])
            self.assertLess(wheels[1][0], native_tests)
            self.assertLess(native_tests, tested[1])
            self.assertLess(wheels[1][0], tested[1])

    def test_rust_coverage_cleanup_failure_prevents_measurement_and_export(self):
        for failed_cleanup in ("workspace", "dev", "release"):
            with self.subTest(failed_cleanup=failed_cleanup), tempfile.TemporaryDirectory() as temporary:
                self.check_rust_cleanup_failure(Path(temporary), failed_cleanup)

    def check_rust_cleanup_failure(self, source, failed_cleanup):
        capture = source / "calls"
        environment = {**os.environ, "SOURCE_ROOT": str(source), "CI_ROOT": str(ROOT),
                       "CALL_LOG": str(capture),
                       "FAILED_CLEANUP": failed_cleanup,
                       "CARGO_LLVM_COV_TARGET_DIR": str(source / "unrelated-target")}
        script = CHECK_FUNCTIONS + r'''
install_python_dependencies() { :; }
cargo() {
  case "$*" in
    'llvm-cov --version') echo 'cargo-llvm-cov 0.9.4'; return ;;
  esac
  printf '%s\t%s\n' "$*" "$CARGO_LLVM_COV_TARGET_DIR" >> "$CALL_LOG"
  case "$*" in
    'llvm-cov clean --workspace --manifest-path support/ptg2_scanner/Cargo.toml')
      [ "$FAILED_CLEANUP" != workspace ] || return 17
      printf 'warning: delegated cleanup failed\n' >&2
      return 0 ;;
    'clean --manifest-path support/ptg2_scanner/Cargo.toml --package ptg2_scanner --target-dir '*)
      profile=dev
      [ "${!#}" != --release ] || profile=release
      [ "$FAILED_CLEANUP" != "$profile" ] || return 17 ;;
    'llvm-cov --manifest-path '*|'llvm-cov report '*) return 93 ;;
  esac
}
timeout() { shift 2; "$@"; }
install_address_canon_wheel() { printf 'unexpected-wheel\n' >> "$CALL_LOG"; }
run_rust
'''
        result = bash_script(input=script, env=environment, capture_output=True, text=True)
        self.assertEqual(result.returncode, 17, result.stderr)
        calls = [line.split("\t") for line in capture.read_text().splitlines()]
        expected = [
            "fmt --manifest-path support/ptg2_scanner/Cargo.toml -- --check",
            "clippy --manifest-path support/ptg2_scanner/Cargo.toml --all-targets -- -D warnings",
            "llvm-cov clean --workspace --manifest-path support/ptg2_scanner/Cargo.toml",
        ]
        coverage_target = str(source / "support/ptg2_scanner/target/llvm-cov-target")
        cleanup = ("clean --manifest-path support/ptg2_scanner/Cargo.toml "
                   "--package ptg2_scanner --target-dir " + coverage_target)
        if failed_cleanup != "workspace":
            expected.append(cleanup)
            self.assertIn("warning: delegated cleanup failed", result.stderr)
        if failed_cleanup == "release":
            expected.append(cleanup + " --release")
        self.assertEqual([call[0] for call in calls], expected)
        self.assertTrue(all(call[1] == coverage_target for call in calls))
        self.assertRegex(result.stdout,
                         r"CI_PHASE end name=rust-coverage elapsed_seconds=\d+ exit_code=17")

    def test_rust_wheel_tests_require_compiled_scalar_capability_when_enrolled(self):
        start = CHECK_FUNCTIONS.index("  ci_phase_begin rust-wheel-tests\n")
        stage = CHECK_FUNCTIONS[start:CHECK_FUNCTIONS.index("  ci_phase_end\n", start)]
        scalar_test = "tests/test_custom_import_scalar_digest.py"
        cases = (
            (False, "raise AssertionError('unexpected extension import')\n", True),
            (True, "custom_import_scalar_frames_v1 = len\n", True),
            (True, "", False),
            (True, "custom_import_scalar_frames_v1 = 0\n", False),
            (True, "custom_import_scalar_frames_v1 = lambda *args: b''\n", False),
            (True, "raise ImportError('synthetic extension import failure')\n", False),
        )
        for present, module_source, success in cases:
            with self.subTest(present=present, module=module_source), tempfile.TemporaryDirectory() as temporary:
                source = Path(temporary)
                (source / "tests").mkdir()
                if present:
                    (source / scalar_test).touch()
                (source / "ptg2_address_canon.py").write_text(module_source)
                environment = {**os.environ, "SOURCE_ROOT": str(source), "PYTHON_BIN": sys.executable,
                               "PYTHONPATH": str(source), "PYTHONDONTWRITEBYTECODE": "1"}
                script = r'''
repository_root=$SOURCE_ROOT
ci_phase_begin() { :; }
python() { "$PYTHON_BIN" "$@"; }
timeout() { printf '%s\n' "$*"; }
run_wheel_tests() {
''' + stage + "\n}\nrun_wheel_tests\n"
                result = subprocess.run(["bash", "-euc", script], cwd=source, env=environment,
                                        capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode == 0, success, result.stderr)
                expected = "--foreground 420s python -m pytest -q tests/test_address_canon_pyo3.py"
                if present:
                    expected += " " + scalar_test
                self.assertEqual(result.stdout.strip(), expected if success else "")

    def test_rust_wheel_tests_require_complete_graph_projection_pair_and_compiled_capability(self):
        start = CHECK_FUNCTIONS.index("  ci_phase_begin rust-wheel-tests\n")
        stage = CHECK_FUNCTIONS[start:CHECK_FUNCTIONS.index("  ci_phase_end\n", start)]
        probe_start = CHECK_FUNCTIONS.index("verify_registry_native_wheel() {\n")
        probe_function = CHECK_FUNCTIONS[probe_start:CHECK_FUNCTIONS.index("\n}\n", probe_start) + 3]
        graph_tests = ("tests/test_custom_import_graph_projection_batch.py",
                       "tests/test_custom_import_graph_projection_pages.py")
        scalar_test = "tests/test_custom_import_scalar_digest.py"
        compiled = "compiled_fixture.custom_import_graph_projection_columns_v1 = custom_import_graph_projection_columns_v1 = compiled_function\n"
        no_import = "raise AssertionError('unexpected extension import')\n"
        cases = (
            ((), no_import, True, ""),
            (graph_tests, compiled, True, ""),
            ((scalar_test, *graph_tests), compiled + "custom_import_scalar_frames_v1 = compiled_function\n", True, ""),
            ((graph_tests[0],), no_import, False, "require both batch and page suites"),
            ((graph_tests[1],), no_import, False, "require both batch and page suites"),
            (graph_tests, "custom_import_graph_projection_columns_v1 = len\n", False, "Native registry"),
            (graph_tests, "", False, "Native registry extension is incomplete"),
            (graph_tests, compiled + "custom_import_graph_projection_columns_v1 = len\n", False,
             "Native registry extension is incomplete"),
            (graph_tests, compiled + "custom_import_graph_projection_columns_v1 = 0\n", False,
             "Native registry extension is incomplete"),
            (graph_tests, compiled + "custom_import_graph_projection_columns_v1 = lambda *args: ()\n", False,
             "Native registry extension is incomplete"),
            (graph_tests, "raise ImportError('synthetic extension import failure')\n", False,
             "synthetic extension import failure"),
        )
        for present, module_source, success, error in cases:
            with self.subTest(present=present, module=module_source), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                source, wheel = root / "source", root / "wheel"
                source.mkdir()
                (source / "tests").mkdir()
                for path in present:
                    (source / path).touch()
                _native_wheel_fixture(wheel, module_source, compiled=True)
                bootstrap = root / "probe.py"
                bootstrap.write_text("import sys\nsys.path.insert(0, sys.argv.pop())\nexec(sys.stdin.read())\n")
                environment = {**os.environ, "SOURCE_ROOT": str(source), "PYTHON_BIN": sys.executable,
                               "PYTHONPATH": str(wheel), "PYTHONDONTWRITEBYTECODE": "1",
                               "WHEEL_ROOT": str(wheel), "PROBE_BOOTSTRAP": str(bootstrap)}
                script = probe_function + r'''
repository_root=$SOURCE_ROOT
ci_phase_begin() { :; }
python() {
  if [ "$1" = -I ]; then
    test "$2" = -
    shift 2
    "$PYTHON_BIN" -I -S "$PROBE_BOOTSTRAP" "$@" "$WHEEL_ROOT"
  else
    "$PYTHON_BIN" "$@"
  fi
}
timeout() { printf '%s\n' "$*"; }
run_wheel_tests() {
''' + stage + "\n}\nrun_wheel_tests\n"
                result = subprocess.run(["bash", "-euc", script], cwd=source, env=environment,
                                        capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode == 0, success, result.stderr)
                expected = "--foreground 420s python -m pytest -q tests/test_address_canon_pyo3.py"
                if present:
                    expected += " " + " ".join(present)
                self.assertEqual(result.stdout.strip(), expected if success else "")
                if not success:
                    self.assertIn(error, result.stderr)
                    self.assertNotIn("unexpected extension import", result.stderr)

    def test_rust_wheel_tests_require_complete_source_suites_and_verified_new_exports(self):
        start = CHECK_FUNCTIONS.index("  ci_phase_begin rust-wheel-tests\n")
        stage = CHECK_FUNCTIONS[start:CHECK_FUNCTIONS.index("  ci_phase_end\n", start)]
        probe_start = CHECK_FUNCTIONS.index("verify_registry_native_wheel() {\n")
        probe_function = CHECK_FUNCTIONS[probe_start:CHECK_FUNCTIONS.index("\n}\n", probe_start) + 3]
        source_export = "custom_import_source_columns_v1"
        fragment_export = "custom_import_graph_document_fragments_v1"
        observation_export = "encode_catalog_observation_page"
        rows_export = "prepare_provider_directory_rows_v1"
        row_lines_export = "prepare_provider_directory_row_lines_v1"
        compiled_source = f"compiled_fixture.{source_export} = {source_export} = compiled_function\n"
        compiled_fragments = f"compiled_fixture.{fragment_export} = {fragment_export} = compiled_function\n"
        compiled_observation = f"compiled_fixture.{observation_export} = {observation_export} = compiled_function\n"
        compiled_rows = f"compiled_fixture.{rows_export} = {rows_export} = compiled_function\n"
        compiled_row_lines = f"compiled_fixture.{row_lines_export} = {row_lines_export} = compiled_function\n"
        valid_source = compiled_source + SOURCE_BOUNDS_SIGNATURE_FIXTURE
        no_import = "raise AssertionError('unexpected extension import')\n"
        cases = [
            ((), no_import, True, ""),
            (SOURCE_COLUMN_WHEEL_TESTS, valid_source, True, ""),
            (GRAPH_FRAGMENT_WHEEL_TESTS[:1], compiled_fragments, True, ""),
            (GRAPH_FRAGMENT_WHEEL_TESTS[1:], no_import, True, ""),
            ((CATALOG_OBSERVATION_WHEEL_TEST,), compiled_observation, True, ""),
            ((PROVIDER_DIRECTORY_ROWS_WHEEL_TEST,), compiled_rows + compiled_row_lines, True, ""),
            ((PROVIDER_DIRECTORY_ROWS_WHEEL_TEST,), compiled_rows, False, "Native registry extension is incomplete"),
            ((PROVIDER_DIRECTORY_ROWS_WHEEL_TEST,), compiled_row_lines, False, "Native registry extension is incomplete"),
            ((*SOURCE_COLUMN_WHEEL_TESTS, *GRAPH_FRAGMENT_WHEEL_TESTS, CATALOG_OBSERVATION_WHEEL_TEST),
             valid_source + compiled_fragments + compiled_observation, True, ""),
            ((CATALOG_OBSERVATION_WHEEL_TEST,), "", False, "Native registry extension is incomplete"),
            ((CATALOG_OBSERVATION_WHEEL_TEST,), f"{observation_export} = len\n", False,
             "Native registry extension is incomplete"),
            ((CATALOG_OBSERVATION_WHEEL_TEST,), compiled_observation +
             f"{observation_export} = lambda *args: []\n", False, "Native registry extension is incomplete"),
            (SOURCE_COLUMN_WHEEL_TESTS, "", False, "Native registry extension is incomplete"),
            (SOURCE_COLUMN_WHEEL_TESTS, f"{source_export} = len\n", False,
             "Native registry extension is incomplete"),
            (SOURCE_COLUMN_WHEEL_TESTS, compiled_source + f"{source_export} = len\n", False,
             "Native registry extension is incomplete"),
            (SOURCE_COLUMN_WHEEL_TESTS, "import _operator\n" +
             f"compiled_fixture.{source_export} = {source_export} = _operator.add\n", False,
             "Native registry extension is incomplete"),
            (SOURCE_COLUMN_WHEEL_TESTS, valid_source +
             "compiled_fixture.__spec__.origin = '/nonexistent/foreign-extension.so'\n", False,
             "no loaded compiled module"),
            (SOURCE_COLUMN_WHEEL_TESTS, compiled_source, False, "bounds signature is incomplete"),
            (SOURCE_COLUMN_WHEEL_TESTS, valid_source.replace("default=False", "default=True"), False,
             "bounds signature is incomplete"),
            (SOURCE_COLUMN_WHEEL_TESTS, valid_source.replace("POSITIONAL_OR_KEYWORD", "POSITIONAL_ONLY"), False,
             "bounds signature is incomplete"),
            (GRAPH_FRAGMENT_WHEEL_TESTS[:1], f"{fragment_export} = len\n", False,
             "Native registry extension is incomplete"),
            (GRAPH_FRAGMENT_WHEEL_TESTS[:1], compiled_fragments + f"{fragment_export} = len\n", False,
             "Native registry extension is incomplete"),
        ]
        cases += [(tuple(path for path in SOURCE_COLUMN_WHEEL_TESTS if path != missing),
                   no_import, False, "require all three suites") for missing in SOURCE_COLUMN_WHEEL_TESTS]
        cases += [((path,), no_import, False, "require all three suites") for path in SOURCE_COLUMN_WHEEL_TESTS]
        for present, module_source, success, error in cases:
            with self.subTest(present=present, module=module_source), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                source, wheel = root / "source", root / "wheel"
                (source / "tests").mkdir(parents=True)
                for path in present:
                    (source / path).touch()
                _native_wheel_fixture(wheel, module_source, compiled=True)
                bootstrap = root / "probe.py"
                bootstrap.write_text("import sys\nsys.path.insert(0, sys.argv.pop())\nexec(sys.stdin.read())\n")
                environment = {**os.environ, "SOURCE_ROOT": str(source), "PYTHON_BIN": sys.executable,
                               "WHEEL_ROOT": str(wheel), "PROBE_BOOTSTRAP": str(bootstrap),
                               "PYTHONDONTWRITEBYTECODE": "1"}
                script = probe_function + r'''
repository_root=$SOURCE_ROOT
ci_phase_begin() { :; }
python() {
  test "$1" = -I && test "$2" = -
  shift 2
  "$PYTHON_BIN" -I -S "$PROBE_BOOTSTRAP" "$@" "$WHEEL_ROOT"
}
timeout() { printf '%s\n' "$*"; }
run_wheel_tests() {
''' + stage + "\n}\nrun_wheel_tests\n"
                result = subprocess.run(["bash", "-euc", script], cwd=source, env=environment,
                                        capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode == 0, success, result.stderr)
                expected = "--foreground 420s python -m pytest -q tests/test_address_canon_pyo3.py"
                if present:
                    expected += " " + " ".join(present)
                self.assertEqual(result.stdout.strip(), expected if success else "")
                if not success:
                    self.assertIn(error, result.stderr)
                    self.assertNotIn("unexpected extension import", result.stderr)

    def test_postgres_roles_create_only_missing_and_reuse_matching_roles(self):
        roles = ("ci_schema_owner", "ci_serving_reader")
        for existing in ((), roles[:1], roles[1:], roles):
            with self.subTest(existing=existing):
                catalog = {role: _ordinary_ci_role() for role in existing}
                connection = SimpleNamespace(
                    fetchrow=AsyncMock(side_effect=lambda _query, role: catalog.get(role)), execute=AsyncMock(),
                )
                prepare = _postgres_preparation_functions()["_prepare_ordinary_roles"]
                asyncio.run(prepare(connection, "'synthetic'"))
                self.assertEqual([call.args[1] for call in connection.fetchrow.await_args_list], list(roles))
                self.assertEqual([call.args[0] for call in connection.execute.await_args_list], [
                    f"CREATE ROLE {role} LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE "
                    "NOREPLICATION NOBYPASSRLS PASSWORD 'synthetic'" for role in roles if role not in existing
                ])
                self.assertEqual(catalog, {role: _ordinary_ci_role() for role in existing})

    def test_postgres_roles_refuse_incompatible_attributes_without_altering_roles(self):
        for role in ("ci_schema_owner", "ci_serving_reader"):
            for field, expected in _ordinary_ci_role().items():
                with self.subTest(role=role, field=field):
                    catalog = {name: _ordinary_ci_role() for name in ("ci_schema_owner", "ci_serving_reader")}
                    catalog[role][field] = not expected
                    before = json.dumps(catalog, sort_keys=True)
                    connection = SimpleNamespace(
                        fetchrow=AsyncMock(side_effect=lambda _query, name: catalog[name]), execute=AsyncMock(),
                    )
                    prepare = _postgres_preparation_functions()["_prepare_ordinary_roles"]
                    with self.assertRaisesRegex(RuntimeError, "incompatible: " + role):
                        asyncio.run(prepare(connection, "'synthetic'"))
                    connection.execute.assert_not_awaited()
                    self.assertEqual(json.dumps(catalog, sort_keys=True), before)

    def test_postgres_roles_reject_bad_credentials_before_creating_serving_roots(self):
        for rejected_role in ("ci_serving_reader", "ci_schema_owner"):
            with self.subTest(role=rejected_role):
                connections = []
                administrator = SimpleNamespace(
                    fetchrow=AsyncMock(side_effect=lambda *_args: _ordinary_ci_role()),
                    fetchval=AsyncMock(side_effect=["'synthetic'", '"baseline_test"']),
                    execute=AsyncMock(), close=AsyncMock(),
                )
                reader = SimpleNamespace(close=AsyncMock())

                async def connect(**settings):
                    connections.append(settings)
                    if settings["user"] == rejected_role:
                        raise RuntimeError("synthetic authentication rejected")
                    return administrator if settings["user"] == "postgres" else reader

                namespace = _postgres_preparation_functions()
                namespace["asyncpg"] = SimpleNamespace(connect=connect)
                environment = dict(HLTHPRT_DB_HOST="127.0.0.1", HLTHPRT_DB_PORT="5440",
                                   HLTHPRT_DB_USER="postgres", HLTHPRT_DB_PASSWORD="synthetic",
                                   HLTHPRT_DB_DATABASE="baseline_test")
                with patch.dict(os.environ, environment), self.assertRaisesRegex(RuntimeError, "authentication rejected"):
                    asyncio.run(namespace["main"]())
                expected = ["postgres", "ci_serving_reader"]
                if rejected_role == "ci_schema_owner":
                    expected.append("ci_schema_owner")
                    reader.close.assert_awaited_once_with()
                self.assertEqual([settings["user"] for settings in connections], expected)
                self.assertTrue(all(settings["password"] == "synthetic" for settings in connections))
                administrator.close.assert_awaited_once_with()
                self.assertFalse(any("CREATE TABLE" in call.args[0] or "ALTER ROLE" in call.args[0]
                                     for call in administrator.execute.await_args_list))

    def test_postgres_baseline_cleanup_follows_migrations_and_refuses_failure(self):
        cases = [(ordinary, failure, cache) for ordinary in (False, True)
                 for failure in ("", "schema", "stamp", "upgrade", "vacuum") for cache in ("", "miss")]
        cases += [(ordinary, failure, "hit") for ordinary in (False, True)
                  for failure in ("", "schema", "restore", "parity", "parity-swap", "parity-copyrow",
                                  "parity-versionrow", "parity-sequence", "parity-sql", "parity-duplicate", "vacuum")]
        cases += [(True, "dump", "miss"), (True, "dump-data", "miss"), (True, "", "exempt")]
        for ordinary, failure, cache in cases:
            with self.subTest(ordinary=ordinary, failure=failure, cache=cache), \
                    tempfile.TemporaryDirectory() as temporary:
                log = Path(temporary) / "calls"
                cache_root = Path(temporary) / "schema-cache"
                if cache in ("hit", "exempt"):
                    cache_root.mkdir()
                    (cache_root / "baseline.sql").write_text("CREATE SCHEMA mrf;\nCOPY mrf.alembic_version FROM stdin;\n")
                    (cache_root / "baseline.sql.data").write_text(
                        "-- Dumped by pg_dump version 18.6\nSET row_security = off;\n"
                        "\\restrict abc\nCOPY mrf.alembic_version FROM stdin;\nhead\n\\.\nCOPY mrf.seed FROM stdin;\nrow\n\\.\n"
                        "COPY mrf.left FROM stdin;\nCOPY marker\nleft\n\\.\nCOPY mrf.right FROM stdin;\nCOPY marker\nright\n\\.\n"
                        "COPY mrf.metadata FROM stdin;\n-- Dumped by pg_dump version 18.6\nduplicate\nduplicate\n\\.\n"
                        "SELECT pg_catalog.setval('mrf.seed_seq', 1, true);\n\\unrestrict abc\n")
                if ordinary:
                    migration = Path(temporary) / "alembic/versions/20261028110000_provider_directory_global_serving.py"
                    migration.parent.mkdir(parents=True)
                    migration.touch()
                environment = {**os.environ, "SOURCE_ROOT": temporary, "CI_ROOT": str(ROOT),
                               "CALL_LOG": str(log), "FAIL_STAGE": failure,
                               "ORDINARY_MIGRATIONS": str(int(ordinary)),
                               "SCHEMA_RESTORE": str(int(cache == "hit")),
                               "PREPARE_SHARD": "core-ptg" if cache == "exempt" else "",
                               "CI_SCHEMA_CACHE": str(cache_root) if cache else "",
                               "DB_USER": "legacy_login", "DB_PASSWORD": "legacy_password",
                               "HLTHPRT_DB_READER_USER": "existing_reader",
                               "HLTHPRT_DB_HOST": "127.0.0.1", "HLTHPRT_DB_PORT": "5440",
                               "HLTHPRT_DB_USER": "postgres", "HLTHPRT_DB_PASSWORD": "synthetic",
                               "HLTHPRT_DB_DATABASE": "baseline_test"}
                script = CHECK_FUNCTIONS + r'''
python() {
  [[ "$*" = "- $ORDINARY_MIGRATIONS $SCHEMA_RESTORE" ]] || return 98
  [[ "$HLTHPRT_DB_USER" = postgres && "$DB_USER" = legacy_login ]] || return 98
  cat >/dev/null
  printf 'schema\n' >> "$CALL_LOG"
  [[ "$FAIL_STAGE" != schema ]] || return 17
}
alembic() {
  if [[ "$ORDINARY_MIGRATIONS" = 1 ]]; then
    [[ "$DB_USER" = ci_schema_owner && "$HLTHPRT_DB_USER" = ci_schema_owner ]] || return 98
    [[ "$DB_PASSWORD" = synthetic && "$HLTHPRT_DB_PASSWORD" = synthetic ]] || return 98
    [[ "$HLTHPRT_DB_READER_USER" = ci_serving_reader ]] || return 98
  else
    [[ "$DB_USER" = legacy_login && "$HLTHPRT_DB_USER" = postgres ]] || return 98
    [[ "$DB_PASSWORD" = legacy_password && "$HLTHPRT_DB_PASSWORD" = synthetic ]] || return 98
    [[ "$HLTHPRT_DB_READER_USER" = existing_reader ]] || return 98
  fi
  printf '%s\n' "$1" >> "$CALL_LOG"
  [[ "$1" != "$FAIL_STAGE" ]] || return 17
}
psql() {
  [[ "$PGPASSWORD" = synthetic ]] || return 98
  if [[ "$*" = "--host 127.0.0.1 --port 5440 --username postgres --dbname baseline_test --set ON_ERROR_STOP=1 --quiet --file $CI_SCHEMA_CACHE/baseline.sql" ]]; then
    [[ "$SCHEMA_RESTORE" = 1 ]] || return 99
    printf 'restore\n' >> "$CALL_LOG"
    [[ "$FAIL_STAGE" != restore ]] || return 17
    return 0
  fi
  [[ "$*" = '--host 127.0.0.1 --port 5440 --username postgres --dbname baseline_test --set ON_ERROR_STOP=1 --command VACUUM (FREEZE, ANALYZE)' ]] || return 99
  printf 'vacuum\n' >> "$CALL_LOG"
  [[ "$FAIL_STAGE" != vacuum ]] || return 17
}
pg_dump() {
  [[ "$PGPASSWORD" = synthetic && -n "$CI_SCHEMA_CACHE" ]] || return 98
  case "$*" in
    '--host 127.0.0.1 --port 5440 --username postgres --dbname baseline_test --exclude-schema tiger --exclude-schema tiger_data --exclude-schema topology')
      [[ "$SCHEMA_RESTORE" = 0 ]] || return 98
      printf 'dump\n' >> "$CALL_LOG"
      [[ "$FAIL_STAGE" != dump ]] || return 17
      printf 'CREATE SCHEMA mrf;\nCOPY mrf.alembic_version FROM stdin;\n' ;;
    '--host 127.0.0.1 --port 5440 --username postgres --dbname baseline_test --data-only --exclude-schema tiger --exclude-schema tiger_data --exclude-schema topology')
      if [[ "$SCHEMA_RESTORE" = 1 ]]; then
        printf 'parity\n' >> "$CALL_LOG"
        printf '%s\n' '-- Dumped by pg_dump version 18.7'
        printf 'SET row_security = %s;\n' "$([[ "$FAIL_STAGE" = parity-sql ]] && echo on || echo off)"
        tail='COPY mrf.left FROM stdin;\nCOPY marker\nleft\n\\.\nCOPY mrf.right FROM stdin;\nCOPY marker\nright\n\\.\n'
        if [[ "$FAIL_STAGE" = parity-swap ]]; then
          # Same lines, rows swapped between tables: the version row must not pass as a seed row.
          printf "\\\\restrict xyz\nCOPY mrf.seed FROM stdin;\nhead\n\\\\.\nCOPY mrf.alembic_version FROM stdin;\nrow\n\\\\.\n${tail}\\\\unrestrict xyz\n"
        elif [[ "$FAIL_STAGE" = parity-copyrow ]]; then
          # A data row that looks like a COPY header must not re-bind the following rows.
          printf "\\\\restrict xyz\nCOPY mrf.seed FROM stdin;\nrow\n\\\\.\nCOPY mrf.alembic_version FROM stdin;\nhead\n\\\\.\nCOPY mrf.left FROM stdin;\nCOPY marker\nright\n\\\\.\nCOPY mrf.right FROM stdin;\nCOPY marker\nleft\n\\\\.\n\\\\unrestrict xyz\n"
        else
          printf "\\\\restrict xyz\nCOPY mrf.seed FROM stdin;\nrow\n\\\\.\nCOPY mrf.alembic_version FROM stdin;\n%s\n\\\\.\n${tail}\\\\unrestrict xyz\n" "$([[ "$FAIL_STAGE" = parity ]] && echo drifted || echo head)"
        fi
        printf 'COPY mrf.metadata FROM stdin;\n-- Dumped by pg_dump version %s\nduplicate\n' \
          "$([[ "$FAIL_STAGE" = parity-versionrow ]] && echo 18.7 || echo 18.6)"
        [[ "$FAIL_STAGE" = parity-duplicate ]] || printf 'duplicate\n'
        printf '\\.\n'
        printf "SELECT pg_catalog.setval('mrf.seed_seq', %s, true);\n" \
          "$([[ "$FAIL_STAGE" = parity-sequence ]] && echo 2 || echo 1)"
      else
        printf 'dump-data\n' >> "$CALL_LOG"
        [[ "$FAIL_STAGE" != dump-data ]] || return 17
        printf '\\restrict abc\nCOPY mrf.alembic_version FROM stdin;\nhead\n\\.\nCOPY mrf.seed FROM stdin;\nrow\n\\.\n\\unrestrict abc\n'
      fi ;;
    *) return 99 ;;
  esac
}
prepare_postgres "$PREPARE_SHARD"
[[ "$DB_USER" = legacy_login && "$HLTHPRT_DB_USER" = postgres ]] || exit 98
[[ "$DB_PASSWORD" = legacy_password && "$HLTHPRT_DB_PASSWORD" = synthetic ]] || exit 98
[[ "$HLTHPRT_DB_READER_USER" = existing_reader ]] || exit 98
printf 'tests\n' >> "$CALL_LOG"
'''
                result = bash_script(input=script, env=environment,
                                        capture_output=True, text=True, timeout=15, check=False)
                self.assertEqual(result.returncode, 1 if failure.startswith("parity") else 17 if failure else 0, result.stderr)
                if cache == "hit":
                    expected = ["schema", "restore", "parity", "vacuum", "tests"]
                elif cache == "exempt":
                    # The exempt lane neither restores the present dump nor writes one.
                    expected = ["schema", "stamp", "upgrade", "vacuum", "tests"]
                else:
                    expected = ["schema", "stamp", "upgrade", *(["dump", "dump-data"] if cache else []), "vacuum", "tests"]
                if failure:
                    expected = expected[:expected.index(failure.split("-")[0] if failure.startswith("parity-") else failure) + 1]
                self.assertEqual(log.read_text().splitlines(), expected)
                if failure.startswith("parity"):
                    self.assertIn("Restored baseline rows differ", result.stderr)
                dump = cache_root / "baseline.sql"
                if cache == "miss" and "dump-data" in expected and failure != "dump-data":
                    self.assertEqual(dump.read_text(), "CREATE SCHEMA mrf;\nCOPY mrf.alembic_version FROM stdin;\n")
                    self.assertEqual((cache_root / "baseline.sql.data").read_text().splitlines()[2:4], ["head", "\\."])
                    self.assertEqual(sorted(path.name for path in cache_root.iterdir()), ["baseline.sql", "baseline.sql.data"])
                elif cache == "miss":
                    self.assertFalse(dump.exists())

    def test_postgres_parallel_preparation_reports_each_failure_without_starting_tests(self):
        for failure in ("python-dependencies", "rust-debug-build", "postgres-prepare", "postgres-tests"):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as temporary:
                environment = {**os.environ, "SOURCE_ROOT": temporary, "CI_ROOT": str(ROOT),
                               "FAIL_PHASE": failure, "CI_DEPS_READY": "0"}
                script = CHECK_FUNCTIONS + r'''
prepare_python_environment() { :; }
install_python_dependencies() {
  ci_phase_begin python-dependencies
  [ "$ci_phase_name" != "$FAIL_PHASE" ] || return 17
  ci_phase_end
}
prepare_debug_rust_binaries() {
  ci_phase_begin rust-debug-build
  [ "$ci_phase_name" != "$FAIL_PHASE" ] || return 17
  ci_phase_end
}
wait_for_service() { [ "$ci_phase_name" != "$FAIL_PHASE" ] || return 17; }
prepare_postgres() { :; }
run_core_postgres() { [ "$ci_phase_name" != "$FAIL_PHASE" ] || return 17; }
run_postgres core
echo unexpected-continuation
'''
                result = bash_script(input=script, env=environment, capture_output=True, text=True)
                self.assertEqual(result.returncode, 17, result.stderr)
                self.assertRegex(result.stdout, rf"CI_PHASE end name={failure} elapsed_seconds=\d+ exit_code=17")
                self.assertNotIn("unexpected-continuation", result.stdout)
                if failure != "postgres-tests":
                    self.assertNotIn("CI_PHASE start name=postgres-tests", result.stdout)

    def test_exact_image_cleanup_covers_failure_and_unavailable_docker(self):
        for build, remove, listing, expected in (
            (0, 0, 0, 0), (17, 0, 0, 17), (0, 23, 0, 1),
            (17, 23, 0, 17), (0, 0, 29, 1), (17, 0, 29, 17),
        ):
            with self.subTest(build=build, remove=remove, listing=listing):
                with tempfile.TemporaryDirectory() as temporary:
                    root = Path(temporary)
                    for relative in IMAGE_VALIDATORS:
                        path = root / relative
                        path.parent.mkdir(parents=True, exist_ok=True)
                        path.touch()
                    env = {**os.environ, "SOURCE_ROOT": temporary, "CI_ROOT": str(ROOT),
                           "SOURCE_SHA": "a" * 40, "GITHUB_RUN_ID": "123", "GITHUB_RUN_ATTEMPT": "2",
                           "STUB_ROOT": temporary, "BUILD_STATUS": str(build),
                           "REMOVE_STATUS": str(remove), "LIST_STATUS": str(listing)}
                    script = CHECK_FUNCTIONS + r'''
git() { printf '%s\n' "$SOURCE_SHA"; }
docker() {
  case "$1 ${2:-}" in
    build*) touch "$STUB_ROOT/image"; return "$BUILD_STATUS" ;;
    'image inspect') printf 'sha256:%064d\n' 0 ;;
    'image ls')
      [ "$LIST_STATUS" = 0 ] || return "$LIST_STATUS"
      [ ! -f "$STUB_ROOT/image" ] || printf 'sha256:synthetic\n'
      ;;
    'image rm')
      printf '%s\n' "$*" >> "$STUB_ROOT/cleanup"
      [ "$REMOVE_STATUS" = 0 ] || return "$REMOVE_STATUS"
      rm "$STUB_ROOT/image"
      ;;
  esac
  return 0
}
run_container_package
'''
                    result = bash_script(input=script, env=env,
                                            capture_output=True, text=True)
                    self.assertEqual(result.returncode, expected, result.stderr)
                    if not listing:
                        self.assertEqual((root / "cleanup").read_text(),
                                         "image rm healthcare-mrf-api:ci-123-2\n")
                    self.assertEqual((root / "image").exists(), bool(remove or listing))

    def test_packaged_contracts_execute_on_tested_image_before_export_and_fail_closed(self):
        for failure in ("none", "provider", "files", "help", "missing-validator"):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                source = root / "source with spaces"
                source.mkdir()
                for relative in IMAGE_VALIDATORS:
                    path = source / relative
                    path.parent.mkdir(parents=True, exist_ok=True)
                    if failure != "missing-validator" or relative != IMAGE_VALIDATORS[-1]:
                        path.touch()
                environment = {**os.environ, "SOURCE_ROOT": str(source), "CI_ROOT": str(ROOT),
                    "SOURCE_SHA": "a" * 40, "GITHUB_REPOSITORY": "EndurantDevs/healthcare-mrf-api",
                    "GITHUB_RUN_ID": "123", "GITHUB_RUN_ATTEMPT": "2", "PUBLIC_CI_EXPORT_IMAGE": "1",
                    "TEST_IMAGE": "sha256:" + "b" * 64, "TEST_PYTHON": sys.executable,
                    "STUB_ROOT": temporary, "FAIL_CHECK": failure}
                script = CHECK_FUNCTIONS + r'''
git() { printf '%s\n' "$SOURCE_SHA"; }
log_call() {
  "$TEST_PYTHON" -c 'import json, os, sys
with open(os.environ["STUB_ROOT"] + "/calls", "a") as output:
    output.write(json.dumps(sys.argv[1:]) + "\n")' "$@"
}
docker() {
  log_call docker "$@"
  case "$1 ${2:-}" in
    build*) touch "$STUB_ROOT/image" ;;
    'image inspect') printf '%s\n' "$TEST_IMAGE" ;;
    'image ls') [ ! -f "$STUB_ROOT/image" ] || printf '%s\n' "$TEST_IMAGE" ;;
    'image rm') command rm "$STUB_ROOT/image" ;;
    run*)
      case "$*" in
        *scripts/smoke/provider_directory_runtime_contract.py*) [ "$FAIL_CHECK" != provider ] || return 17 ;;
        *RECEIPT_AUTHORITY_ROLE_ENV*) [ "$FAIL_CHECK" != files ] || return 17 ;;
        */run/healthporta-validation/cutover-ready.py*) [ "$FAIL_CHECK" != help ] || return 17 ;;
      esac ;;
  esac
  return 0
}
python3() { [ "${2:-}" = prepare-engine ] || log_call python3 "$@"; }
run_container_package
'''
                result = bash_script(input=script, env=environment, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0 if failure == "none" else 1 if failure == "missing-validator" else 17,
                                 result.stderr)
                calls = [json.loads(line) for line in (root / "calls").read_text().splitlines()]
                self.assertEqual(calls[-2:], [
                    ["docker", "image", "rm", "healthcare-mrf-api:ci-123-2"],
                    ["docker", "image", "ls", "--quiet", "healthcare-mrf-api:ci-123-2"],
                ])
                self.assertFalse((root / "image").exists())
                exports = [call for call in calls if call[0] == "python3"]
                if failure != "none":
                    self.assertFalse(exports)
                    continue
                self.assertEqual(exports, [["python3", str(ROOT / "scripts/source_image.py"), "export", environment["TEST_IMAGE"]]])
                portable = [call for call in calls if call[:2] == ["docker", "run"] and any(
                    "provider_directory_runtime_contract.py" in arg or "RECEIPT_AUTHORITY_ROLE_ENV" in arg
                    or "/run/healthporta-validation/cutover-ready.py" in arg for arg in call)]
                self.assertEqual(len(portable), 3)
                for call in portable:
                    self.assertEqual(call[call.index("--network") + 1], "none")
                    self.assertEqual(call[call.index("--platform") + 1], "linux/amd64")
                    self.assertIn(environment["TEST_IMAGE"], call)
                    self.assertIn("--rm", call)
                    self.assertLess(calls.index(call), calls.index(exports[0]))
                mounted = [call[index + 1] for call in portable for index, arg in enumerate(call) if arg == "--mount"]
                self.assertEqual(len(mounted), 4)
                for relative in IMAGE_VALIDATORS:
                    self.assertTrue(any(f"source={source}/{relative}," in mount and mount.endswith(",readonly") for mount in mounted))
                checks = portable[1][-1]
                for required in ("test -f /opt/alembic/versions/20260712120000_ptg2_v3_shared_schema.py",
                                 "test -f /opt/alembic/versions/20260810110000_ptg_wave_receipt_authority.py",
                                 "test -f /opt/process/ptg_wave_receipt_process_authority.py",
                                 "grep -Fq RECEIPT_AUTHORITY_ROLE_ENV"):
                    self.assertIn(required, checks)
                self.assertEqual(portable[2][-2:], ["/run/healthporta-validation/cutover-ready.py", "--help"])


    def test_optional_npi_archive_postgres_test_uses_only_the_core_postgres_lane(self):
        test_paths = (
            "tests/test_npi_result_archive_postgres.py",
            "tests/test_npi_optional_read_savepoints_postgres.py",
        )
        dsn = "postgresql://postgres:postgres@localhost:5432/ptg2_v3_lifecycle_test_ci_runner"
        for present in (False, True):
            with self.subTest(present=present), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                source = root / "source"
                (source / "tests").mkdir(parents=True)
                for required in REQUIRED_IMPORT_NATIVE_TESTS:
                    (source / required).write_text("# synthetic PostgreSQL test\n", encoding="utf-8")
                if present:
                    for test_path in test_paths:
                        (source / test_path).write_text("# optional PostgreSQL test\n")
                call_log = root / "calls"
                env = {
                    **os.environ,
                    "SOURCE_ROOT": str(source),
                    "CI_ROOT": str(ROOT),
                    "CI_DEPS_READY": "1",
                    "COVERAGE_BASE_SHA": "a" * 40,
                    "HLTHPRT_DB_USER": "postgres",
                    "HLTHPRT_DB_PASSWORD": "postgres",
                    "HLTHPRT_NPI_RESULT_ARCHIVE_TEST_DSN": "",
                    "HLTHPRT_PUBLIC_EVIDENCE_STORAGE_POSTGRES_DSN": "",
                    "CALL_LOG": str(call_log),
                }
                script = CHECK_FUNCTIONS + r'''
mapfile() { capacity_tests=(tests/test_capacity_placeholder.py); }
prepare_debug_rust_binaries() { :; }
install_address_canon_wheel() { :; }
create_test_database() { :; }
drop_test_database() { :; }
run_scoped_archive_postgres() { :; }
run_scoped_archive_postgres_body() { run_scoped_archive_postgres "$@"; }
python() {
  printf '%s\t%s\t%s\n' "${HLTHPRT_NPI_RESULT_ARCHIVE_TEST_DSN:-}" \
    "${HLTHPRT_PUBLIC_EVIDENCE_STORAGE_POSTGRES_DSN:-}" "$*" >> "$CALL_LOG"
}
timeout() {
  shift 2
  "$@"
}
run_python_main 0
run_core_postgres "postgresql://postgres:postgres@localhost:5432/ptg2_v3_lifecycle_test_ci_runner"
'''
                bash_script(input=(script).encode(), cwd=source, env=env, check=True)
                calls = call_log.read_text().splitlines()
                for index, test_path in enumerate(test_paths):
                    matching = [call for call in calls if test_path in call]
                    if not present:
                        self.assertEqual(matching, [])
                        continue
                    ignored = [call for call in matching if f"--ignore {test_path}" in call]
                    executed = [call for call in matching if f"--ignore {test_path}" not in call]
                    self.assertEqual(len(ignored), 1)
                    self.assertTrue(ignored[0].startswith("\t\t"))
                    prefix = f"{dsn}\t\t" if index == 0 else f"\t{dsn}\t"
                    self.assertEqual(executed, [f"{prefix}-m pytest -q {test_path}"])

    def test_custom_import_verification_requires_complete_clean_trios(self):
        self._check_custom_import_native_capabilities(
            CUSTOM_IMPORT_VERIFICATION_CAPABILITIES, "custom_import_verification_native_test_paths")

    def test_custom_import_rejection_requires_complete_clean_source(self):
        self._check_custom_import_native_capabilities(
            (CUSTOM_IMPORT_REJECTION_CAPABILITY,), "custom_import_rejection_native_test_path")

    def _check_custom_import_native_capabilities(self, capabilities, selector):
        complete = tuple(path for capability in capabilities for path in capability)
        layouts = [(), ("alembic/versions/20261019010000_custom_import_build_continuation.py",)]
        layouts += list(capabilities)
        layouts += [complete[:3 * count] for count in range(2, len(capabilities) + 1)]
        cases = [(paths, "", "") for paths in layouts]
        for capability in capabilities:
            cases += [((path,), path, "partial") for path in capability]
            cases += [(tuple(path for path in capability if path != missing), missing, "partial")
                      for missing in capability]
        cases += [(complete, path, stage) for path in complete
                  for stage in ("symlink", "dangling", "directory", "dirty", "staged", "untracked")]
        for paths, changed, stage in cases:
            with self.subTest(paths=paths, changed=changed, stage=stage), tempfile.TemporaryDirectory() as temporary:
                source = Path(temporary)
                for name in paths:
                    path = source / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.touch()
                if stage in {"symlink", "dangling"}:
                    path = source / changed
                    path.unlink()
                    target = source / ("absent" if stage == "dangling" else "target")
                    if stage == "symlink":
                        target.touch()
                    path.symlink_to(target)
                elif stage == "directory":
                    path = source / changed
                    path.unlink()
                    path.mkdir()
                script = CHECK_FUNCTIONS + r'''
git() {
  if [[ "$1" = -C ]]; then shift 2; fi
  case "$1" in
    diff) [[ "$FAIL_STAGE" != dirty && "$FAIL_STAGE" != staged ]] || [[ "${!#}" != "$CHANGED_PATH" ]] ;;
    ls-files) [[ "$FAIL_STAGE" != untracked ]] || [[ "${!#}" != "$CHANGED_PATH" ]] ;;
    *) return 99 ;;
  esac
}
"$CAPABILITY_SELECTOR"
'''
                result = bash_script(input=script, cwd=source, capture_output=True, text=True, timeout=10,
                    env={**os.environ, "SOURCE_ROOT": str(source), "CI_ROOT": str(ROOT),
                         "FAIL_STAGE": stage, "CHANGED_PATH": changed,
                         "CAPABILITY_SELECTOR": selector}, check=False)
                self.assertEqual(result.returncode, int(bool(stage)), result.stderr)
                if not stage:
                    expected = [capability[-1] for capability in capabilities
                                if all(path in paths for path in capability)]
                    self.assertEqual(result.stdout.splitlines(), expected)
                else:
                    expected_error = ("not clean tracked source" if stage in {"dirty", "staged", "untracked"}
                                      else "Missing or invalid native capability")
                    self.assertIn(expected_error, result.stderr)

    def test_custom_import_verification_routes_native_families_and_checks_reports(self):
        self._check_reported_custom_import_routes(CUSTOM_IMPORT_VERIFICATION_CAPABILITIES, native_lane="registry-14")

    def test_custom_import_rejection_runs_separately_from_snapshot_readers_and_checks_both_reports(self):
        self._check_reported_custom_import_routes(
            (CUSTOM_IMPORT_REJECTION_CAPABILITY,), CUSTOM_IMPORT_SNAPSHOT_READ_TESTS,
            native_lane="core-snapshots-2", reader_lanes=("registry-4", "registry-47"))

    def _check_reported_custom_import_routes(self, capabilities, reader_paths=(), *, native_lane, reader_lanes=()):
        native_paths = tuple(capability[-1] for capability in capabilities)
        reader_groups = {lane: sorted(reader_paths)[index::2] for index, lane in enumerate(reader_lanes)}
        group_lanes = [(native_lane, native_paths[-1])] + [(lane, group[0]) for lane, group in reader_groups.items()]
        cases = [(lane, len(capabilities), "", native_paths[-1]) for lane in
                 ("core-services", "core-services-2", "core-imports", "core-imports-2", "core-snapshots", "core-snapshots-2", "core-ptg",
                  *(lane for lane, _ in group_lanes), "all", "legacy")]
        cases += [(native_lane, count, "", native_paths[-1]) for count in range(len(capabilities))]
        cases += [(lane, len(capabilities), stage, failure_path) for lane, failure_path in group_lanes for stage in ("create", "setup")]
        report_failures = [(native_lane, path) for path in native_paths] + group_lanes[1:]
        cases += [(lane, len(capabilities), stage, failure_path)
                  for lane, failure_path in report_failures
                  for stage in ("pytest", "missing-report", "empty", "skipped", "error", "failure", "duplicate", "wrong-family", "missing-family")]
        cases += [(lane, len(capabilities), "wrong-node", group[0]) for lane, group in reader_groups.items()]
        for lane, count, stage, failure_path in cases:
            with self.subTest(lane=lane, count=count, stage=stage, failure=failure_path), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                source, runner, log = root / "source", root / "runner", root / "calls"
                runner.mkdir()
                selected = capabilities[:count]
                for name in (*REQUIRED_IMPORT_NATIVE_TESTS, *(reader_paths if count else ()),
                             *(path for capability in selected for path in capability)):
                    path = source / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.touch()
                if reader_paths and count:
                    write_snapshot_sharder(source)
                environment = {
                    **os.environ, "SOURCE_ROOT": str(source), "CI_ROOT": str(ROOT),
                    "CI_DEPS_READY": "1", "COVERAGE_BASE_SHA": "a" * 40,
                    "RUNNER_TEMP": str(runner), "CALL_LOG": str(log), "PYTHON_BIN": sys.executable,
                    "COVERAGE_FILE": str(root / "coverage"), "HLTHPRT_DB_USER": "synthetic",
                    "EXPECTED_COVERAGE_FILE": str(root / "coverage"),
                    "PYTEST_ADDOPTS": "--cov=process --cov-append --cov-report=",
                    "HLTHPRT_DB_PASSWORD": "synthetic", "HLTHPRT_CUSTOM_IMPORT_POSTGRES_DSN": "",
                    "ROUTE_LANE": lane, "FAIL_STAGE": stage, "FAILURE_PATH": failure_path,
                }
                script = CHECK_FUNCTIONS + r'''
git() { return 0; }
mapfile() { capacity_tests=(tests/test_capacity_placeholder.py); }
prepare_debug_rust_binaries() { :; }
install_address_canon_wheel() { :; }
run_import_family_postgres() { :; }
create_test_database() {
  printf 'create\t%s\n' "$1" >> "$CALL_LOG"
  if [[ "$FAIL_STAGE" = create ]]; then return 19; fi
}
drop_test_database() { printf 'drop\t%s\n' "$1" >> "$CALL_LOG"; }
psql() {
  if [[ "$FAIL_STAGE" = setup ]]; then return 23; fi
}
timeout() {
  [ "$1" = --foreground ] || return 97
  export ACTIVE_TIMEOUT=$2
  shift 2
  "$@"
}
python() {
  if [ "$1" = - ]; then "$PYTHON_BIN" "$@"; return "$?"; fi
  if [[ "$1:${2:-}:${3:-}" = '-m:pytest:-q' && " $* " = *' --junitxml '* ]]; then
    [[ "$COVERAGE_FILE" = "$EXPECTED_COVERAGE_FILE" ]] || return 97
    [[ "$PYTEST_ADDOPTS" = '--cov=process --cov-append --cov-report=' ]] || return 97
    shift 3
    local test_paths=()
    while [ "$#" -gt 0 ] && [ "$1" != --junitxml ]; do
      if [[ "$1" = @* ]]; then
        while IFS= read -r nodeid; do test_paths+=("${nodeid%%::*}"); done < "${1#@}"
      else
        test_paths+=("$1")
      fi
      shift
    done
    [ "$#" = 2 ] || return 97
    local report=$2 report_stage=
    if [[ " ${test_paths[*]} " = *" $FAILURE_PATH "* ]]; then report_stage=$FAIL_STAGE; fi
    printf 'native\t%s\t%s\t%s\t%s' "$HLTHPRT_CUSTOM_IMPORT_POSTGRES_DSN" \
      "$HLTHPRT_DB_DATABASE" "$ACTIVE_TIMEOUT" "$report" >> "$CALL_LOG"
    printf '\t%s' "${test_paths[@]}" >> "$CALL_LOG"
    printf '\n' >> "$CALL_LOG"
    if [[ "$report_stage" = pytest ]]; then return 17; fi
    if [[ "$report_stage" = missing-report ]]; then return 0; fi
    "$PYTHON_BIN" - "$report" "$report_stage" "$FAILURE_PATH" "${test_paths[@]}" <<'PY'
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

report, stage, failure_path, *test_paths = sys.argv[1:]
suite = ET.Element("testsuite")
if stage != "empty":
    for test_path in test_paths:
        failure = stage if test_path == failure_path else ""
        if failure == "missing-family":
            continue
        classname = "tests.unrelated" if failure == "wrong-family" else test_path.removesuffix(".py").replace("/", ".")
        name = "test_unselected" if failure == "wrong-node" else "test_native"
        case = ET.SubElement(suite, "testcase", classname=classname, name=name)
        if failure in {"skipped", "error", "failure"}:
            ET.SubElement(case, failure)
        if failure == "duplicate":
            ET.SubElement(suite, "testcase", classname=classname, name="test_native")
suite.set("tests", str(len(suite)))
Path(report).write_text(ET.tostring(suite, encoding="unicode"))
PY
  else
    printf 'portable\t%s\n' "$*" >> "$CALL_LOG"
  fi
}
for shard in 0 1 2 3 4 5; do run_python_main "$shard" || exit "$?"; done
if [ "$ROUTE_LANE" = legacy ]; then
  run_core_postgres postgresql://synthetic || exit "$?"
else
  run_core_postgres postgresql://synthetic "$ROUTE_LANE" || exit "$?"
fi
printf 'complete\n' >> "$CALL_LOG"
'''
                result = bash_script(input=script, cwd=source, env=environment,
                                        capture_output=True, text=True, timeout=30, check=False)
                expected_status = {"create": 19, "setup": 23, "pytest": 17}.get(stage, 1 if stage else 0)
                self.assertEqual(result.returncode, expected_status, result.stderr)
                calls = log.read_text().splitlines()
                portable = [call for call in calls if "--ci-shard-count 6" in call]
                self.assertEqual(len(portable), 6)
                for call in portable:
                    for capability in capabilities:
                        self.assertEqual(call.split().count(capability[-1]), int(capability in selected))
                        if capability in selected:
                            self.assertIn("--ignore " + capability[-1], call)
                        self.assertNotIn("--ignore " + capability[1] + " ", call + " ")
                native = [call.split("\t") for call in calls if call.startswith("native\t")]
                expected_groups = []
                if count and lane in reader_groups:
                    expected_groups.append(reader_groups[lane])
                if count and lane in {"all", "legacy"}:
                    expected_groups.extend(reader_groups.values())
                if count and lane in {native_lane, "all", "legacy"}:
                    expected_groups.extend([path] for path in native_paths[:count])
                expected_calls = expected_groups
                if stage in {"create", "setup"}:
                    expected_calls = []
                elif stage:
                    failed_group = next(index for index, group in enumerate(expected_groups) if failure_path in group)
                    expected_calls = expected_groups[:failed_group + 1]
                self.assertEqual([call[5:] for call in native], expected_calls)
                created = [call.removeprefix("create\t") for call in calls if call.startswith("create\t")]
                dropped = [call.removeprefix("drop\t") for call in calls if call.startswith("drop\t")]
                self.assertEqual(dropped, created)
                if lane == native_lane or lane in reader_groups:
                    self.assertEqual(len(created), 1 if stage in {"create", "setup"} else len(expected_calls))
                self.assertEqual(calls.count("complete"), int(not stage))
                self.assertEqual(len({call[2] for call in native}), len(native))
                self.assertEqual(len({call[4] for call in native}), len(native))
                for _, dsn, database, deadline, report, *_paths in native:
                    self.assertRegex(database, r"^hc_custom_import_test_[0-9a-f]{32}$")
                    self.assertEqual(dsn, "postgresql://synthetic:synthetic@127.0.0.1:5440/" + database)
                    self.assertEqual(deadline, "420s")
                    self.assertEqual(calls.count("create\t" + database), 1)
                    self.assertEqual(calls.count("drop\t" + database), 1)
                    self.assertFalse(Path(report).exists())
                self.assertEqual(list(runner.iterdir()), [])

    def test_bulk_snapshot_groups_preserve_inputs_and_cleanup_before_failure_returns(
        self,
    ):
        """Exercise real scoped orchestration with only database and pytest transports replaced."""
        paths = CUSTOM_IMPORT_BULK_NATIVE_TESTS
        layouts = ((), paths[:1], paths[-1:], paths[::2], paths[1:5], paths)
        cases = [(layout, "") for layout in layouts] + [
            (paths, paths[0]),
            (paths, paths[-1]),
        ]
        for present, failure in cases:
            with (
                self.subTest(present=present, failure=failure),
                tempfile.TemporaryDirectory() as temporary,
            ):
                root = Path(temporary)
                (root / "tests").mkdir()
                for path in present:
                    (root / path).touch()
                call_log = root / "calls"
                coverage = str(root / ".coverage")
                addopts = "--cov=process --cov-branch --cov-append"
                environment = {
                    **os.environ,
                    "SOURCE_ROOT": str(root),
                    "CI_ROOT": str(ROOT),
                    "RUNNER_TEMP": str(root),
                    "CALL_LOG": str(call_log),
                    "HLTHPRT_DB_USER": "synthetic",
                    "HLTHPRT_DB_PASSWORD": "synthetic",
                    "COVERAGE_FILE": coverage,
                    "PYTEST_ADDOPTS": addopts,
                    "FAILURE_PATH": failure,
                }
                dsn_prefix = (
                    f"postgresql://{environment['HLTHPRT_DB_USER']}:{environment['HLTHPRT_DB_PASSWORD']}"
                    "@127.0.0.1:5440/"
                )
                script = (
                    CHECK_FUNCTIONS
                    + r"""
create_test_database() { printf 'create\t%s\n' "$1" >> "$CALL_LOG"; }
drop_test_database() { printf 'drop\t%s\n' "$1" >> "$CALL_LOG"; }
psql() { :; }
timeout() {
  printf 'timeout\t%s\t%s\n' "$1" "$2" >> "$CALL_LOG"
  shift 2
  "$@"
}
python() {
  printf 'pytest\t%s\t%s\t%s\t%s\n' "$HLTHPRT_CUSTOM_IMPORT_POSTGRES_DSN" \
    "$COVERAGE_FILE" "$PYTEST_ADDOPTS" "$*" >> "$CALL_LOG"
  local path
  for path in "$@"; do
    if [[ "$path" = "$FAILURE_PATH" ]]; then return 17; fi
  done
}
status=0
run_core_postgres postgresql://synthetic core-snapshots-2 && printf 'complete\n' >> "$CALL_LOG" || status=$?
exit "$status"
"""
                )
                result = bash_script(input=script,
                    cwd=root,
                    env=environment,
                    capture_output=True,
                    text=True,
                    timeout=15,
                    check=False,
                )
                self.assertEqual(result.returncode, 17 if failure else 0, result.stderr)
                calls = [line.split("\t") for line in call_log.read_text().splitlines()]
                expected = [
                    list(present[index : index + 3])
                    for index in range(0, len(present), 3)
                ]
                if failure:
                    stopped = next(
                        index
                        for index, group in enumerate(expected)
                        if failure in group
                    )
                    expected = expected[: stopped + 1]
                native = [call for call in calls if call[0] == "pytest"]
                self.assertEqual([call[4].split()[3:] for call in native], expected)
                self.assertTrue(
                    all(call[2:4] == [coverage, addopts] for call in native)
                )
                created = [call[1] for call in calls if call[0] == "create"]
                self.assertEqual(len(created), len(expected))
                self.assertEqual(len(set(created)), len(created))
                self.assertEqual(
                    [call[1] for call in calls if call[0] == "drop"], created
                )
                self.assertEqual(
                    [call for call in calls if call[0] == "timeout"],
                    [["timeout", "--foreground", "420s"] for _ in expected],
                )
                self.assertEqual(calls.count(["complete"]), int(not failure))
                self.assertEqual(
                    [call[1] for call in native],
                    [dsn_prefix + name for name in created],
                )

    def test_custom_import_postgres_tests_use_bounded_scoped_databases(self):
        """Route all import suites through bounded native groups, not skipped shards."""

        required_test_paths = REQUIRED_IMPORT_NATIVE_TESTS
        installed_test_path = "tests/test_custom_import_installed_operator_postgres.py"
        acquisition_test_path = "tests/test_custom_import_installed_acquisition_postgres.py"
        acquisition_dependencies = (
            installed_test_path,
            "tests/custom_import_installed_acquisition.py",
            "tests/custom_import_postgres_support.py",
            "tests/test_custom_import_snowflake_operator_cli.py",
        )
        mixed_test_paths = (
            "tests/test_custom_import_provider_list.py",
            "tests/test_custom_import_provider_geo_sql.py",
        )
        lifecycle_test_paths = (
            "tests/test_custom_import_execution_postgres.py",
            "tests/test_custom_import_publication_postgres.py",
        )
        materialization_test_paths = (
            "tests/test_custom_import_materialization_postgres.py",
            "tests/test_custom_import_read_core_postgres.py",
            "tests/test_custom_import_runner_postgres.py",
            "tests/test_custom_import_https_candidate_postgres.py",
            "tests/test_custom_import_definition_store_postgres.py",
        )
        capture_test_paths = (
            "tests/test_custom_import_capture_store_postgres.py",
            "tests/test_custom_import_segmented_capture_postgres.py",
            "tests/test_custom_import_capture_pending_postgres.py",
            "tests/test_custom_import_snowflake_capture_postgres.py",
            required_test_paths[0],
        )
        build_test_paths = (
            "tests/test_custom_import_bounded_build_postgres.py",
            "tests/test_custom_import_build_source_postgres.py",
            "tests/test_custom_import_build_source_batch_postgres.py",
            "tests/test_custom_import_admission_actions_postgres.py",
            "tests/test_custom_import_build_output_postgres.py",
            "tests/test_custom_import_segmented_runner_postgres.py",
        )
        build_family_paths = (build_test_paths[0], build_test_paths[2])
        build_source_paths = (build_test_paths[1], build_test_paths[3])
        operator_test_paths = (
            "tests/test_custom_import_operator_postgres.py",
            "tests/test_custom_import_registration_authority_postgres.py",
            "tests/test_custom_import_registration_authority_route_postgres.py",
            "tests/test_custom_import_registration_authority_migration_postgres.py",
            "tests/test_custom_import_provider_query_postgres.py",
            "tests/test_custom_import_provider_hydration_postgres.py",
        ) + mixed_test_paths
        family_test_paths = required_test_paths[1:]
        snapshot_test_paths = CUSTOM_IMPORT_SNAPSHOT_READ_TESTS
        rejection_test_paths = (CUSTOM_IMPORT_REJECTION_CAPABILITY[-1],)
        bulk_test_paths = CUSTOM_IMPORT_BULK_NATIVE_TESTS
        test_groups = (lifecycle_test_paths, materialization_test_paths, capture_test_paths,
                       build_family_paths, build_source_paths, operator_test_paths[:4], operator_test_paths[4:],
                       build_test_paths[4:], (installed_test_path, acquisition_test_path), family_test_paths,
                       snapshot_test_paths, rejection_test_paths, bulk_test_paths[:3], bulk_test_paths[3:])
        groups_by_lane = {"core-imports": test_groups[:2], "registry-8": (build_family_paths, build_source_paths),
                          "core-imports-2": (operator_test_paths[:4],), "registry-11": (operator_test_paths[4:],),
                          "core-services": (), "registry-31": (capture_test_paths,),
                          "core-snapshots": (build_test_paths[4:],), "registry-41": ((installed_test_path, acquisition_test_path),),
                          "registry-9": (family_test_paths,), "registry-4": (snapshot_test_paths,),
                          "registry-47": (snapshot_test_paths,),
                          "core-snapshots-2": (rejection_test_paths, bulk_test_paths[:3], bulk_test_paths[3:]),
                          "core-ptg": (), "all": test_groups, "legacy": test_groups}
        required_by_lane = {"core-imports": (), "core-imports-2": (), "core-services": (), "registry-31": required_test_paths[:1],
                            "core-snapshots": (), "registry-9": family_test_paths, "core-snapshots-2": (), "core-ptg": (),
                            "all": required_test_paths}
        home_lanes = tuple(lane for lane in groups_by_lane if lane not in ("all", "legacy"))
        historical_tail_paths = (
            "tests/test_cms_doctors_archive_postgres.py",
            "tests/test_tiger_result_archive_postgres.py",
            "tests/test_pharmacy_economics_snapshot_postgres.py",
            "tests/test_ptg_wave_recovery_storage_postgres.py",
            "tests/test_uhc_semantic_build_postgres.py",
            "tests/test_ptg2_candidate_audit_batch_postgres.py",
        )
        test_paths = tuple(path for group in test_groups for path in group)
        optional_capture_paths = lifecycle_test_paths + materialization_test_paths + capture_test_paths[:-1]
        optional_build_paths = build_test_paths + operator_test_paths
        optional_test_paths = (optional_capture_paths + optional_build_paths + (installed_test_path, acquisition_test_path)
                               + snapshot_test_paths + rejection_test_paths + bulk_test_paths)
        legacy_optional_paths = tuple(path for path in optional_test_paths if path not in (installed_test_path, acquisition_test_path))
        dsn = "postgresql://postgres:postgres@localhost:5432/ptg2_v3_lifecycle_test_ci_runner"
        archive_url = "postgresql://postgres:postgres@127.0.0.1:5440"
        present_path_sets = ((), *((path,) for path in optional_test_paths),
                             optional_capture_paths, optional_build_paths, legacy_optional_paths, optional_test_paths)
        cases = [(lane, (*required_by_lane.get(lane, ()), *paths), "", "") for lane in home_lanes for paths in present_path_sets
                 if not lane.startswith("registry-") or not paths
                 or any(path in paths for group in groups_by_lane[lane] for path in group)]
        snapshot_lane_indexes = {"registry-4": 0, "registry-47": 1}
        for lane, groups in groups_by_lane.items():
            for group in groups:
                failure_path = group[0]
                if group == snapshot_test_paths and lane in snapshot_lane_indexes:
                    failure_path = sorted(group)[snapshot_lane_indexes[lane]]
                cases.append((lane, test_paths, failure_path, ""))
        cases += [(lane, test_paths, family_test_paths[1], "") for lane in ("registry-9", "all")]
        cases += [(lane, test_paths, build_test_paths[-1], "") for lane in ("core-snapshots", "all")]
        cases += [(lane, test_paths, build_test_paths[3], "") for lane in ("registry-8", "all")]
        cases += [(lane, test_paths, acquisition_test_path, "") for lane in ("registry-41", "all")]
        cases += [(lane, tuple(path for path in required if path != missing), "", missing)
                  for lane, required in required_by_lane.items() for missing in required]
        cases += [("registry-9", tuple(path for path in family_test_paths if path != missing)
                   + build_test_paths[4:], "", missing) for missing in family_test_paths]
        cases += [(lane, (*required_by_lane.get(lane, ()), acquisition_test_path), "", missing)
                  for lane in ("registry-41", "all") for missing in acquisition_dependencies]
        cases += [(lane, test_paths, "", "") for lane in ("core-imports", "registry-8", "core-imports-2", "registry-11", "core-services", "all", "legacy")]
        cases += [("all", required_test_paths, "", "")]
        cases += [(lane, (*required_test_paths, *snapshot_test_paths), "", "") for lane in ("all", "legacy")]
        complete_routes_by_lane = {}
        for offset in range(0, len(cases), 4):
            with ExitStack() as temporaries:
                prepared, pending = [], []
                for lane, present_paths, failure_path, missing_path in cases[offset:offset + 4]:
                    if acquisition_test_path in present_paths:
                        present_paths = tuple(dict.fromkeys((*present_paths, *acquisition_dependencies)))
                    if CUSTOM_IMPORT_REJECTION_CAPABILITY[-1] in present_paths:
                        present_paths = tuple(dict.fromkeys((*present_paths, *CUSTOM_IMPORT_REJECTION_CAPABILITY)))
                    root = Path(temporaries.enter_context(tempfile.TemporaryDirectory()))
                    source = root / "source"
                    (source / "tests").mkdir(parents=True)
                    for test_path in present_paths:
                        (source / test_path).parent.mkdir(parents=True, exist_ok=True)
                        (source / test_path).write_text("# synthetic PostgreSQL test\n", encoding="utf-8")
                    if missing_path in acquisition_dependencies:
                        (source / missing_path).unlink()
                    if rejection_test_paths[0] in present_paths:
                        write_snapshot_sharder(source)
                    for test_path in (*historical_tail_paths[:3], "tests/test_uhc_semantic_build_postgres.py"):
                        (source / test_path).write_text("# synthetic PostgreSQL test\n", encoding="utf-8")
                    call_log = root / "calls"
                    env = {
                        **os.environ,
                        "SOURCE_ROOT": str(source),
                        "CI_ROOT": str(ROOT),
                        "CI_DEPS_READY": "1",
                        "COVERAGE_BASE_SHA": "a" * 40,
                        "HLTHPRT_DB_USER": "postgres",
                        "HLTHPRT_DB_PASSWORD": "postgres",
                        "HLTHPRT_CUSTOM_IMPORT_POSTGRES_DSN": "",
                        "RUNNER_TEMP": str(root),
                        "COVERAGE_FILE": str(root / "coverage"),
                        "CALL_LOG": str(call_log),
                        "FAILURE_PATH": failure_path,
                        "ROUTE_LANE": lane,
                        "PYTHON_BIN": sys.executable,
                    }
                    script = CHECK_FUNCTIONS + r'''
git() { return 0; }
mapfile() { capacity_tests=(tests/test_capacity_placeholder.py); }
prepare_debug_rust_binaries() { :; }
install_address_canon_wheel() { :; }
create_test_database() { :; }
drop_test_database() { :; }
run_scoped_archive_postgres() {
  if [[ "${4:-}" = @* ]]; then
    local selection_paths=() nodeid
    while IFS= read -r nodeid; do selection_paths+=("${nodeid%%::*}"); done < "${4#@}"
    set -- "$1" "$2" "$3" "${selection_paths[@]}" "${@:5}"
  fi
  printf '%s\n' "$*" >> "$CALL_LOG"
  for test_path in "$@"; do
    if [ "$test_path" = "$FAILURE_PATH" ]; then return 17; fi
  done
  if [[ " $* " = *' --junitxml '* ]]; then
    "$PYTHON_BIN" - "$@" <<'PY'
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

paths = sys.argv[4:-2]
assert sys.argv[-2] == "--junitxml"
suite = ET.Element("testsuite", tests=str(len(paths)))
for path in paths:
    ET.SubElement(suite, "testcase", classname=path.removesuffix(".py").replace("/", "."), name="test_native")
Path(sys.argv[-1]).write_text(ET.tostring(suite, encoding="unicode"))
PY
  fi
}
run_scoped_archive_postgres_body() { run_scoped_archive_postgres "$@"; }
python() {
  if [ "$1" = - ]; then "$PYTHON_BIN" "$@"; return "$?"; fi
  printf '%s\t%s\n' "${HLTHPRT_CUSTOM_IMPORT_POSTGRES_DSN:-}" "$*" >> "$CALL_LOG"
}
timeout() {
  shift 2
  "$@"
}
run_python_main 0
if [ "$ROUTE_LANE" = legacy ]; then
  run_core_postgres "postgresql://postgres:postgres@localhost:5432/ptg2_v3_lifecycle_test_ci_runner"
else
  run_core_postgres "postgresql://postgres:postgres@localhost:5432/ptg2_v3_lifecycle_test_ci_runner" "$ROUTE_LANE"
fi
'''
                    prepared.append((lane, present_paths, failure_path, missing_path))
                    pending.append((root, source, root, call_log, script, env, ""))
                results = self._run_optional_native_cases(pending, timeout=None)
                for (lane, present_paths, failure_path, missing_path), (root, source, _, call_log, result) in zip(
                        prepared, results, strict=True):
                    with self.subTest(lane=lane, present_paths=present_paths, failure=failure_path):
                        if isinstance(result, (OSError, subprocess.SubprocessError)):
                            raise result
                        self.assertEqual(result.returncode, 1 if missing_path else (17 if failure_path else 0), result.stderr)
                        if missing_path:
                            missing_kind = "installed import dependency" if missing_path in acquisition_dependencies else "native import test"
                            self.assertIn(f"Missing required {missing_kind}: {missing_path}", result.stderr)
                            if lane != "all":
                                self.assertFalse(any(call.startswith("hc_custom_import_test_")
                                                     for call in call_log.read_text().splitlines()))
                            continue
                        calls = call_log.read_text().splitlines()
                        main_call = next(call for call in calls if "--ci-shard-count 6" in call)
                        for test_path in test_paths:
                            if test_path in required_test_paths or (test_path in present_paths and test_path not in mixed_test_paths):
                                self.assertIn(f"--ignore {test_path}", main_call)
                                self.assertEqual(main_call.split().count(test_path), 1)
                            else:
                                self.assertNotIn(test_path, main_call)
                        executions = [
                            call
                            for call in calls
                            if call.startswith(f"{dsn}\t-m pytest -q")
                            and any(test_path in call for test_path in test_paths)
                        ]
                        routes = [call for call in calls if call.startswith("hc_custom_import_test_")]
                        for index, route in enumerate(routes):
                            arguments = route.split()
                            if "--junitxml" in arguments:
                                self.assertEqual(arguments[-2], "--junitxml")
                                self.assertFalse(Path(arguments[-1]).exists())
                                routes[index] = " ".join(arguments[:-2])
                        expected_groups = [
                            [path for path in group if path in present_paths]
                            for group in groups_by_lane.get(lane, ()) if any(path in present_paths for path in group)
                        ]
                        for index, group in enumerate(expected_groups):
                            if not set(group).issubset(snapshot_test_paths):
                                continue
                            if rejection_test_paths[0] in present_paths:
                                first, second = sorted(group)[::2], sorted(group)[1::2]
                                selected = {"registry-4": [first], "registry-47": [second]}.get(lane, [first, second])
                                expected_groups[index:index + 1] = [part for part in selected if part]
                            elif lane == "registry-47":
                                expected_groups.pop(index)
                            break
                        if failure_path:
                            failed_group = next(i for i, group in enumerate(expected_groups) if failure_path in group)
                            expected_groups = expected_groups[:failed_group + 1]
                        self.assertEqual(executions, [])
                        expected_route_count = sum(
                            1 + int(
                                group == list(family_test_paths)
                                or (set(group).issubset(build_source_paths) and failure_path not in group)
                            )
                            for group in expected_groups
                        )
                        self.assertEqual(len(routes), expected_route_count)
                        if not failure_path and all(path in present_paths for path in test_paths):
                            complete_counts = {"core-snapshots": 1, "registry-41": 1, "registry-9": 2, "registry-4": 1,
                                               "registry-47": 1, "core-snapshots-2": 3}
                            if lane in complete_counts:
                                self.assertEqual(len(routes), complete_counts[lane])
                        databases = [route.split()[0] for route in routes]
                        self.assertEqual(len(databases), len(set(databases)))
                        for route in routes:
                            self.assertRegex(
                                route,
                                rf"^hc_custom_import_test_[0-9a-f]{{32}} "
                                rf"HLTHPRT_CUSTOM_IMPORT_POSTGRES_DSN {re.escape(archive_url)}(?: |$)",
                            )
                        route_index = 0
                        for expected_paths in expected_groups:
                            if expected_paths == list(family_test_paths):
                                self.assertCountEqual(
                                    [route.split()[3:] for route in routes[route_index:route_index + 2]],
                                    [[path] for path in family_test_paths],
                                )
                                route_index += 2
                                continue
                            expected_arguments = list(expected_paths)
                            if set(expected_paths).issubset(build_source_paths):
                                for shard in range(1 if failure_path in expected_paths else 2):
                                    self.assertEqual(
                                        routes[route_index].split()[3:],
                                        expected_arguments + [
                                            "-p", "scripts.ci.shard_pytest_nodeids",
                                            "--ci-shard-count", "2", "--ci-shard-index", str(shard),
                                        ],
                                    )
                                    route_index += 1
                                continue
                            if expected_paths[0] == installed_test_path:
                                expected_arguments += ["-n", "2", "--dist", "worksteal", "--durations=9", "-vv"]
                            self.assertEqual(routes[route_index].split()[3:], expected_arguments)
                            route_index += 1
                        combines = [call.split("\t", 1)[1].split() for call in calls if "\t-m coverage combine" in call]
                        combines_expected = list(family_test_paths) in expected_groups and failure_path not in family_test_paths
                        self.assertEqual(len(combines), int(combines_expected))
                        if combines:
                            self.assertEqual(combines[0][:4], ["-m", "coverage", "combine", "--append"])
                            self.assertEqual([Path(path).name for path in combines[0][4:]],
                                             [Path(path).name for path in family_test_paths])
                            self.assertEqual(len({Path(path).parent for path in combines[0][4:]}), 1)
                            self.assertFalse(Path(combines[0][4]).parent.exists())
                        tails = [path for call in calls if "--ignore" not in call
                                 for path in historical_tail_paths if path in call.split()]
                        expected_tails = list(historical_tail_paths) if lane in ("core-imports-2", "all", "legacy") and not failure_path else []
                        self.assertEqual(tails, expected_tails)
                        if not failure_path and all(path in present_paths for path in test_paths):
                            import_paths = lifecycle_test_paths + materialization_test_paths + build_test_paths[:4] + operator_test_paths
                            complete_routes_by_lane[lane] = [route.split()[3:] for route in routes
                                                             if route.split()[3] in import_paths]
                            complete_routes_by_lane[lane] += [call.split("\t", 1)[1].split()[3:] for call in calls
                                                              if "\t-m pytest -q " in call
                                                              and call.split("\t", 1)[1].split()[3] in historical_tail_paths]
        imports_2 = complete_routes_by_lane["core-imports-2"]
        combined = (complete_routes_by_lane["core-imports"] + complete_routes_by_lane["registry-8"]
                    + imports_2[:1] + complete_routes_by_lane["registry-11"] + imports_2[1:])
        self.assertEqual(combined, complete_routes_by_lane["all"])
        self.assertEqual(combined, complete_routes_by_lane["legacy"])
        self.assertEqual(len(combined), 13)
        paths = [path for group in combined for path in group if path.startswith("tests/")]
        for path in build_source_paths:
            self.assertEqual(paths.count(path), 2)
            paths.remove(path)
        self.assertEqual(len(paths), len(set(paths)))

    def test_import_family_pair_isolates_inputs_and_joins_before_combining(self):
        paths = REQUIRED_IMPORT_NATIVE_TESTS[1:]
        for failure, combine_status, expected in (("", 0, 0), (paths[0], 0, 17),
                                                   (paths[1], 0, 17), ("", 23, 23)):
            with self.subTest(failure=failure, combine_status=combine_status), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                base = root / "earlier-coverage"
                base.write_text("earlier\n")
                result = bash_script(input=_import_family_pair_script(), capture_output=True, text=True, timeout=10,
                    env={**_import_family_environment(root), "FAILURE_PATH": failure, "COMBINE_STATUS": str(combine_status)},
                    check=False,
                )
                self.assertEqual(result.returncode, expected, result.stderr)
                calls = (root / "calls").read_text().splitlines()
                started = [call.split("\t")[1:] for call in calls if call.startswith("started\t")]
                self.assertCountEqual([call[0] for call in started], paths)
                self.assertEqual(len({call[1] for call in started}), 2)
                self.assertEqual(len({call[2] for call in started}), 2)
                self.assertNotIn(str(base), [call[2] for call in started])
                self.assertCountEqual([call.split("\t")[1] for call in calls if call.startswith("finished\t")], paths)
                combines = [call.split("\t")[1:] for call in calls if call.startswith("combine\t")]
                self.assertEqual(len(combines), int(not failure))
                expected_base = ["earlier", *paths] if expected == 0 else ["earlier"]
                self.assertEqual(base.read_text().splitlines(), expected_base)
                self.assertFalse(list(root.glob("healthcare-family-coverage.*")))
                self.assertTrue(all(not Path(call[2]).exists() for call in started))

    def test_import_family_cancellation_drains_dispatch_before_bookkeeping(self):
        for location, signum, expected in (("pair", "SIGTERM", 143), ("pair", "SIGINT", 130),
                                           ("scope", "SIGTERM", 143)):
            with self.subTest(location=location, signum=signum):
                temporary = tempfile.TemporaryDirectory()
                self.addCleanup(temporary.cleanup)
                root = Path(temporary.name)
                self.addCleanup(_stop_import_family_workers, root)
                _import_family_process_files(root)
                (root / "earlier-coverage").write_text("earlier\n")
                functions = _import_family_signal_hook(CHECK_FUNCTIONS, location, signum)
                with (root / "stdout").open("w") as stdout, (root / "stderr").open("w") as stderr:
                    result = bash_script(input=(_import_family_cancellation_script(functions)).encode(),
                        stdout=stdout, stderr=stderr, timeout=10, env=_import_family_environment(root),
                        check=False,
                    )
                self.assertEqual(result.returncode, expected, (root / "stderr").read_text())
                calls = (root / "calls").read_text().splitlines()
                dispatched = [call.split("\t")[2:] for call in calls if call.startswith("dispatch\t")]
                receivers = [int(line.split()[1]) for line in (root / "stdout").read_text().splitlines()]
                self.assertEqual(len(dispatched), 2)
                if location == "pair":
                    self.assertEqual(len({int(parent) for _, parent in dispatched}), 1)
                    self.assertEqual(receivers, [int(dispatched[0][1])])
                else:
                    self.assertCountEqual(receivers, [int(pid) for pid, _ in dispatched])
                created = [call.split("\t")[1] for call in calls if call.startswith("create\t")]
                dropped = [call.split("\t")[1] for call in calls if call.startswith("drop\t")]
                self.assertEqual(len(set(created)), 2)
                self.assertCountEqual(created, dropped, (root / "stderr").read_text())
                self.assertNotIn("unexpected combine", calls)
                for path in REQUIRED_IMPORT_NATIVE_TESTS[1:]:
                    name = Path(path).name
                    self.assertTrue((root / (name + ".finished")).exists())
                    pid = int((root / (name + ".started")).read_text())
                    with self.assertRaises(ProcessLookupError):
                        os.kill(pid, 0)
                self.assertEqual((root / "earlier-coverage").read_text(), "earlier\n")
                self.assertFalse(list(root.glob("healthcare-family-coverage.*")))
                self.assertFalse(list(root.glob("healthcare-installed-drain.*")))

    def test_supervised_archive_cleanup_ignores_signals_after_process_drain(self):
        script = CHECK_FUNCTIONS + r'''
create_test_database() { printf 'create\n' >> "$CALL_LOG"; }
drop_test_database() {
  printf 'drop started\n' >> "$CALL_LOG"
  "$PYTHON_BIN" -c 'import os, signal; os.kill(os.getppid(), getattr(signal, os.environ["DROP_SIGNAL"]))'
  printf 'drop finished\n' >> "$CALL_LOG"
}
psql() { :; }
python() {
  test "$1" = "$CI_ROOT/scripts/healthcare/supervise_installed.py"
  printf 'drained\n' > "$2"
  printf 'supervised\n' >> "$CALL_LOG"
  return "$TEST_STATUS"
}
run_scoped_archive_postgres hc_custom_import_test_0123456789abcdef0123456789abcdef \
  HLTHPRT_CUSTOM_IMPORT_POSTGRES_DSN postgresql://synthetic \
  tests/test_custom_import_identical_children_postgres.py
'''
        for signum in ("SIGTERM", "SIGINT"):
            for status in (0, 17):
                with self.subTest(signum=signum, status=status), tempfile.TemporaryDirectory() as temporary:
                    root = Path(temporary)
                    result = bash_script(input=script, capture_output=True, text=True, timeout=5,
                        env={**_import_family_environment(root), "DROP_SIGNAL": signum, "TEST_STATUS": str(status)},
                        check=False,
                    )
                    self.assertEqual(result.returncode, status, result.stderr)
                    self.assertEqual((root / "calls").read_text().splitlines(),
                                     ["create", "supervised", "drop started", "drop finished"])
                    self.assertFalse(list(root.glob("healthcare-installed-drain.*")))

    def test_import_family_cancellation_during_database_setup_cleans_exact_database(self):
        script = CHECK_FUNCTIONS + r'''
create_test_database() {
  printf 'create\t%s\n' "$1" >> "$CALL_LOG"
  "$PYTHON_BIN" -c 'import os, signal; os.kill(os.getppid(), signal.SIGTERM)'
}
drop_test_database() { printf 'drop\t%s\n' "$1" >> "$CALL_LOG"; }
psql() { printf 'unexpected extension setup\n' >> "$CALL_LOG"; return 99; }
python() { printf 'unexpected supervisor\n' >> "$CALL_LOG"; return 99; }
timeout() { printf 'unexpected combine\n' >> "$CALL_LOG"; return 99; }
run_import_family_postgres postgresql://synthetic
'''
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            result = bash_script(input=script, capture_output=True, text=True, timeout=5,
                env=_import_family_environment(root), check=False,
            )
            self.assertEqual(result.returncode, 143, result.stderr)
            calls = [call.split("\t") for call in (root / "calls").read_text().splitlines()]
            created = [call[1] for call in calls if call[0] == "create"]
            self.assertEqual(len(set(created)), 2)
            self.assertCountEqual([call[1] for call in calls if call[0] == "drop"], created)
            self.assertEqual(len(calls), 4)
            self.assertFalse(list(root.glob("healthcare-family-coverage.*")))
            self.assertFalse(list(root.glob("healthcare-installed-drain.*")))

    def test_optional_import_database_routes_cleanup_after_success_and_failure(self):
        routes = (
            ("cms_doctors_archive", "HLTHPRT_CMS_DOCTORS_ARCHIVE_TEST_DSN", "cms_archive_test_"),
            ("tiger_result_archive", "HLTHPRT_TIGER_ARCHIVE_TEST_DSN", "tiger_archive_test_"),
            ("pharmacy_economics_snapshot", "HLTHPRT_PHARMACY_ECON_POSTGRES_DSN", None),
        )
        dsn = "postgresql://postgres:postgres@localhost:5432/ptg2_v3_lifecycle_test_ci_runner"
        cases = [(lane, fail) for lane in ("core-imports", "core-imports-2", "core-services", "core-ptg", "all") for fail in (False, True)]
        for module, variable, prefix in routes:
            for lane, fail in cases:
                with self.subTest(module=module, lane=lane, fail=fail), tempfile.TemporaryDirectory() as temporary:
                    root = Path(temporary)
                    source = root / "source"
                    (source / "tests").mkdir(parents=True)
                    for required in REQUIRED_IMPORT_NATIVE_TESTS:
                        (source / required).write_text("# synthetic PostgreSQL test\n", encoding="utf-8")
                    test_path = f"tests/test_{module}_postgres.py"
                    (source / test_path).write_text("# synthetic PostgreSQL test\n", encoding="utf-8")
                    call_log = root / "calls"
                    env = {
                        **os.environ, "SOURCE_ROOT": str(source), "CI_ROOT": str(ROOT),
                        "CI_DEPS_READY": "1", "COVERAGE_BASE_SHA": "a" * 40,
                        "HLTHPRT_DB_USER": "postgres",
                        "HLTHPRT_DB_PASSWORD": "postgres", "CALL_LOG": str(call_log),
                        "ROUTE_TEST": test_path, "ROUTE_VARIABLE": variable,
                        "ROUTE_FAILURE": "1" if fail else "0", "ROUTE_LANE": lane,
                    }
                    script = CHECK_FUNCTIONS + r'''
mapfile() { capacity_tests=(tests/test_capacity_placeholder.py); }
prepare_debug_rust_binaries() { :; }
install_address_canon_wheel() { :; }
create_test_database() { printf 'create\t%s\n' "$1" >> "$CALL_LOG"; }
drop_test_database() { printf 'drop\t%s\n' "$1" >> "$CALL_LOG"; }
run_scoped_archive_postgres() { :; }
run_scoped_archive_postgres_body() { run_scoped_archive_postgres "$@"; }
python() {
  printf '%s\t%s\n' "${!ROUTE_VARIABLE:-}" "$*" >> "$CALL_LOG"
  if [[ "$*" = "-m pytest -q $ROUTE_TEST" && "$ROUTE_FAILURE" = 1 ]]; then
    return 23
  fi
}
timeout() { shift 2; "$@"; }
run_python_main 0
run_core_postgres "postgresql://postgres:postgres@localhost:5432/ptg2_v3_lifecycle_test_ci_runner" "$ROUTE_LANE"
'''
                    result = bash_script(input=script, cwd=source, env=env, capture_output=True, text=True)
                    selected = lane in ("core-imports-2", "all")
                    self.assertEqual(result.returncode == 0, not (fail and selected), result.stderr)
                    calls = call_log.read_text().splitlines()
                    main_call = next(call for call in calls if "--ci-shard-count 6" in call)
                    self.assertIn(f"--ignore {test_path}", main_call)
                    executions = [call for call in calls if call.endswith(f"\t-m pytest -q {test_path}")]
                    if not selected:
                        self.assertEqual(executions, [])
                        if prefix is not None:
                            self.assertFalse(any(prefix in call for call in calls))
                        continue
                    self.assertEqual(len(executions), 1)
                    actual_dsn = executions[0].split("\t", 1)[0]
                    if prefix is None:
                        self.assertEqual(actual_dsn, dsn)
                    else:
                        self.assertRegex(actual_dsn, rf"^{dsn.rsplit('/', 1)[0]}/{prefix}[0-9a-f]{{32}}$")
                        database = actual_dsn.rsplit("/", 1)[1]
                        self.assertEqual(calls.count(f"create\t{database}"), 1)
                        self.assertEqual(calls.count(f"drop\t{database}"), 1)
                        self.assertLess(calls.index(f"create\t{database}"), calls.index(executions[0]))
                        self.assertGreater(calls.index(f"drop\t{database}"), calls.index(executions[0]))

    def test_secondary_import_tail_preserves_owned_cleanup_and_failure_order(self):
        paths = ("tests/test_ptg_wave_recovery_storage_postgres.py", "tests/test_uhc_semantic_build_postgres.py",
                 "tests/test_ptg2_candidate_audit_batch_postgres.py")
        databases = ("ptg_import_wave_recovery_test_ci_runner", "uhc_semantic_test_ci_runner")
        dsn = "postgresql://postgres:postgres@localhost:5432/base"
        for lane in ("core-imports", "core-imports-2"):
            for failure in ("", *paths):
                with self.subTest(lane=lane, failure=failure), tempfile.TemporaryDirectory() as temporary:
                    root = Path(temporary)
                    (root / "tests").mkdir()
                    for name in (
                        "test_uhc_semantic_build_postgres.py",
                        "test_uhc_semantic_build_lifecycle.py",
                        "test_uhc_retained_dataset_postgres.py",
                    ):
                        (root / "tests" / name).write_text("# synthetic test\n", encoding="utf-8")
                    log = root / "calls"
                    log.touch()
                    script = CHECK_FUNCTIONS + r'''
create_test_database() { printf 'create\t%s\n' "$1" >> "$CALL_LOG"; }
drop_test_database() { printf 'drop\t%s\n' "$1" >> "$CALL_LOG"; }
python() {
  printf 'test\t%s\t%s\t%s\t%s\n' "$4" "${HLTHPRT_PTG_IMPORT_WAVE_RECOVERY_POSTGRES_DSN:-}" \
    "${HLTHPRT_UHC_SEMANTIC_POSTGRES_DSN:-}" "$HLTHPRT_DB_DATABASE" >> "$CALL_LOG"
  [ "$4" != "$FAILURE_PATH" ] || return 23
}
timeout() { shift 2; "$@"; }
run_core_postgres "$BASE_DSN" "$ROUTE_LANE"
'''
                    env = {**os.environ, "SOURCE_ROOT": str(root), "CI_ROOT": str(ROOT), "CALL_LOG": str(log),
                           "HLTHPRT_DB_USER": "postgres", "HLTHPRT_DB_PASSWORD": "postgres",
                           "HLTHPRT_DB_DATABASE": "base", "HLTHPRT_PTG_IMPORT_WAVE_RECOVERY_POSTGRES_DSN": "",
                           "HLTHPRT_UHC_SEMANTIC_POSTGRES_DSN": "", "BASE_DSN": dsn,
                           "ROUTE_LANE": lane, "FAILURE_PATH": failure}
                    result = bash_script(input=script, env=env, capture_output=True, text=True)
                    selected = lane == "core-imports-2"
                    self.assertEqual(result.returncode, (23 if failure == paths[-1] else 1) if selected and failure else 0,
                                     result.stderr)
                    calls = [line.split("\t") for line in log.read_text().splitlines()]
                    expected = list(paths[:paths.index(failure) + 1] if failure else paths) if selected else []
                    self.assertEqual([row[1] for row in calls if row[0] == "test"], expected)
                    owned = list(databases[:min(len(expected), 2)])
                    self.assertEqual([row[1] for row in calls if row[0] == "create"], owned)
                    self.assertEqual([row[1] for row in calls if row[0] == "drop"], owned)
                    for row in (row for row in calls if row[0] == "test"):
                        if row[1] in paths[:2]:
                            index = paths.index(row[1])
                            self.assertEqual(row[2 + index], dsn.rsplit("/", 1)[0] + "/" + databases[index])
                            self.assertLess(calls.index(["create", databases[index]]), calls.index(row))
                            self.assertGreater(calls.index(["drop", databases[index]]), calls.index(row))
                            self.assertEqual(row[-1], databases[index] if index else "base")

    def test_retired_uhc_provider_file_postgres_batches_skip_when_absent(self):
        dsn = "postgresql://postgres:postgres@localhost:5432/base"
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "tests").mkdir()
            log = root / "calls"
            log.touch()
            script = CHECK_FUNCTIONS + r'''
create_test_database() { printf 'create\t%s\n' "$1" >> "$CALL_LOG"; }
drop_test_database() { printf 'drop\t%s\n' "$1" >> "$CALL_LOG"; }
env() { while [[ "$1" == *=* ]]; do export "$1"; shift; done; "$@"; }
python() { printf 'test\t%s\n' "$*" >> "$CALL_LOG"; }
timeout() { shift 2; "$@"; }
run_core_postgres "$BASE_DSN" core-imports-2
run_provider_profile_postgres "$BASE_DSN" profile-storage
'''
            env = {
                **os.environ,
                "SOURCE_ROOT": str(root),
                "CI_ROOT": str(ROOT),
                "CALL_LOG": str(log),
                "HLTHPRT_DB_USER": "postgres",
                "HLTHPRT_DB_PASSWORD": "postgres",
                "HLTHPRT_DB_DATABASE": "base",
                "BASE_DSN": dsn,
            }
            result = bash_script(input=script, env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            logged = log.read_text()
            self.assertNotIn("uhc_semantic_test_ci_runner", logged)
            self.assertNotIn("test_uhc_semantic_build_postgres.py", logged)
            self.assertNotIn("uhc_retained_admission_test_ci_runner", logged)
            self.assertNotIn("test_uhc_retained_admission_postgres.py", logged)
            self.assertIn("ptg_frozen_binding_test_ci_runner", logged)
            self.assertIn("test_ptg2_candidate_audit_batch_postgres.py", logged)

    def test_result_archive_postgres_tests_use_isolated_databases(self):
        test_paths = (
            "tests/test_entity_address_result_generation_postgres.py",
            "tests/test_mrf_result_archive_postgres.py",
            "tests/test_reference_family_archive_postgres.py",
            "tests/test_reference_family_result_generation_postgres.py",
            "tests/test_nucc_reference_result_generation_postgres.py",
            "tests/test_geo_census_reference_family_postgres.py",
            "tests/test_geo_reference_family_postgres.py",
            "tests/test_mrf_address_publication_postgres.py",
            "tests/test_mrf_publication_receipt_postgres.py",
            "tests/test_provider_quality_reference_family_postgres.py",
            "tests/test_clinical_reference_family_postgres.py",
            "tests/test_clinical_reference_generation_migration_postgres.py",
            "tests/test_clinical_reference_bootstrap_postgres.py",
            "tests/test_places_zcta_handoff_postgres.py",
            "tests/test_places_zcta_cancel_postgres.py",
        )
        dsn = "postgresql://postgres:postgres@localhost:5432/ptg2_v3_lifecycle_test_ci_runner"
        publication = "tests/test_mrf_publication_receipt_postgres.py"
        routes = (
            (tuple(path for path in test_paths[2:] if path != publication), 0, "hc_reference_family_"),
            ((publication,), 0, "hc_reference_family_"),
            ((test_paths[0],), 1, "hc_address_generation_"),
            ((test_paths[1],), 2, "hc_mrf_archive_"),
        )
        cases = [(lane, failed_path) for lane in ("core-services", "core-imports", "all")
                 for failed_path in ("", test_paths[2], publication, test_paths[0], test_paths[1], *test_paths[-5:])]
        for lane, failed_path in cases:
            with self.subTest(lane=lane, failed_path=failed_path), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                source = root / "source"
                (source / "tests").mkdir(parents=True)
                for required in REQUIRED_IMPORT_NATIVE_TESTS:
                    (source / required).write_text("# synthetic PostgreSQL test\n", encoding="utf-8")
                for test_path in test_paths:
                    (source / test_path).write_text("# synthetic PostgreSQL test\n", encoding="utf-8")
                call_log = root / "calls"
                env = {
                    **os.environ,
                    "SOURCE_ROOT": str(source),
                    "CI_ROOT": str(ROOT),
                    "CI_DEPS_READY": "1",
                    "COVERAGE_BASE_SHA": "a" * 40,
                    "HLTHPRT_DB_USER": "postgres",
                    "HLTHPRT_DB_PASSWORD": "postgres",
                    "CALL_LOG": str(call_log),
                    "ROUTE_LANE": lane,
                    "ROUTE_FAILURE": failed_path,
                }
                script = CHECK_FUNCTIONS + r'''
mapfile() { capacity_tests=(tests/test_capacity_placeholder.py); }
prepare_debug_rust_binaries() { :; }
install_address_canon_wheel() { :; }
create_test_database() { printf 'create\t%s\n' "$1" >> "$CALL_LOG"; }
drop_test_database() { printf 'drop\t%s\n' "$1" >> "$CALL_LOG"; }
run_scoped_archive_postgres() { :; }
run_scoped_archive_postgres_body() { run_scoped_archive_postgres "$@"; }
python() {
  printf '%s\t%s\t%s\t%s\n' \
    "${HLTHPRT_REFERENCE_FAMILY_ARCHIVE_TEST_DSN:-}" \
    "${HLTHPRT_ENTITY_ADDRESS_GENERATION_TEST_DSN:-}" \
    "${HLTHPRT_MRF_RESULT_ARCHIVE_TEST_DSN:-}" \
    "$*" >> "$CALL_LOG"
  if [[ -n "$ROUTE_FAILURE" && "$*" != *"--ignore"* && " $* " = *" $ROUTE_FAILURE "* ]]; then
    return 23
  fi
}
timeout() {
  shift 2
  "$@"
}
run_python_main 0
run_core_postgres "postgresql://postgres:postgres@localhost:5432/ptg2_v3_lifecycle_test_ci_runner" "$ROUTE_LANE"
'''
                result = bash_script(input=script, cwd=source, env=env, capture_output=True, text=True)
                self.assertEqual(result.returncode, int(bool(failed_path) and lane != "core-imports"), result.stderr)
                calls = call_log.read_text().splitlines()
                main_call = next(call for call in calls if "--ci-shard-count 6" in call)
                for test_path in test_paths:
                    self.assertIn(f"--ignore {test_path}", main_call)

                stopped = False
                expected_databases = []
                for paths, column, prefix in routes:
                    executions = [call for call in calls if "--ignore" not in call
                                  and any(test_path in call for test_path in paths)]
                    selected = lane != "core-imports" and not stopped
                    self.assertEqual(len(executions), int(selected))
                    if not selected:
                        continue
                    execution = executions[0]
                    fields = execution.split("\t")
                    self.assertEqual(shlex.split(fields[-1]), ["-m", "pytest", "-q", *paths])
                    actual_dsn = fields[column]
                    self.assertRegex(actual_dsn, rf"^{dsn.rsplit('/', 1)[0]}/{prefix}[0-9a-f]{{32}}$")
                    database = actual_dsn.rsplit("/", 1)[1]
                    expected_databases.append(database)
                    self.assertEqual(calls.count(f"create\t{database}"), 1)
                    self.assertEqual(calls.count(f"drop\t{database}"), 1)
                    self.assertLess(calls.index(f"create\t{database}"), calls.index(execution))
                    self.assertGreater(calls.index(f"drop\t{database}"), calls.index(execution))
                    stopped = failed_path in paths
                created = [call.removeprefix("create\t") for call in calls if call.startswith("create\t")]
                dropped = [call.removeprefix("drop\t") for call in calls if call.startswith("drop\t")]
                prefixes = tuple(prefix for _paths, _column, prefix in routes)
                self.assertEqual([database for database in created if database.startswith(prefixes)], expected_databases)
                self.assertEqual(created, dropped)
                self.assertEqual(len(created), len(set(created)))


    def test_native_wheel_staging_and_reuse_validate_one_digest_bound_wheel(self):
        wheel_name = "ptg2_address_canon-0.0.0-cp314-cp314-linux_x86_64.whl"
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            (source / "support/ptg2_scanner").mkdir(parents=True)
            output = root / "artifact"
            script = CHECK_FUNCTIONS + r"""
install_python_dependencies() { printf 'deps\n' >> "$CALL_LOG"; }
rustc() { echo "rustc $RUSTC_VERSION"; }
python() {
  case "$*" in
    '-m maturin build '*)
      printf 'build\t%s\t%s\n' "$PWD" "$*" >> "$CALL_LOG"
      printf 'synthetic wheel\n' > "${!#}/$WHEEL_NAME" ;;
    *) command python3 "$@" ;;
  esac
}
stage_native_wheel "$OUTPUT_DIRECTORY"
"""
            log = root / "calls"
            environment = {**os.environ, "CI_ROOT": str(ROOT), "SOURCE_ROOT": str(source), "CALL_LOG": str(log),
                           "OUTPUT_DIRECTORY": str(output), "WHEEL_NAME": wheel_name, "RUSTC_VERSION": "1.100.0"}
            # The build site keeps the pinned toolchain guarantee that consumers no longer check.
            rejected = bash_script(input=script, text=True, capture_output=True, timeout=10,
                                      env=environment)
            self.assertEqual(rejected.returncode, 1, rejected.stderr)
            self.assertEqual(log.read_text().splitlines(), ["deps"])
            self.assertFalse(output.exists() and any(output.iterdir()))
            log.unlink()
            result = bash_script(input=script, text=True, capture_output=True, timeout=10,
                                    env={**environment, "RUSTC_VERSION": "1.101.0"})
            self.assertEqual(result.returncode, 0, result.stderr)
            calls = log.read_text().splitlines()
            self.assertEqual(calls[0], "deps")
            self.assertTrue(calls[1].startswith(f"build\t{source / 'support/ptg2_scanner'}\t-m maturin build --locked --features python-extension --out "))
            self.assertEqual(sorted(path.name for path in output.iterdir()), sorted([wheel_name, "ptg2-address-canon-wheel.sha256"]))
            digest = hashlib.sha256(b"synthetic wheel\n").hexdigest()
            self.assertEqual((output / "ptg2-address-canon-wheel.sha256").read_text(), f"{digest}  {wheel_name}\n")
            self.assertRegex(result.stdout, r"CI_PHASE end name=rust-wheel-build elapsed_seconds=\d+ exit_code=0")

            # A relative output directory resolves against the source root, not the crate directory.
            log.unlink()
            relative = bash_script(input=script, text=True, capture_output=True, timeout=10,
                                      env={**environment, "RUSTC_VERSION": "1.101.0", "OUTPUT_DIRECTORY": "relative-artifact"})
            self.assertEqual(relative.returncode, 0, relative.stderr)
            self.assertEqual(sorted(path.name for path in (source / "relative-artifact").iterdir()),
                             sorted([wheel_name, "ptg2-address-canon-wheel.sha256"]))
            self.assertFalse((source / "support/ptg2_scanner/relative-artifact").exists())

            # The dispatcher requires an explicit output directory.
            usage = subprocess.run(["bash", str(ROOT / "scripts/healthcare/check"), "native-wheel"], text=True,
                                   capture_output=True, timeout=10,
                                   env={**os.environ, "CI_ROOT": str(ROOT), "SOURCE_ROOT": str(source)})
            self.assertEqual(usage.returncode, 2)
            self.assertIn("native-wheel OUTPUT_DIRECTORY", usage.stderr)

        reuse_script = CHECK_FUNCTIONS + r"""
python() { printf 'python\t%s\n' "$*" >> "$CALL_LOG"; return 99; }
uv() {
  printf 'uv\t%s\n' "$*" >> "$CALL_LOG"
  if [[ "$FAIL_STAGE" = install && "$*" = '--no-config pip install '* ]]; then return 17; fi
  if [[ "$FAIL_STAGE" = check && "$*" = '--no-config pip check '* ]]; then return 23; fi
}
install_address_canon_wheel
"""
        for stage, expected in (("ok", 0), ("relative-ok", 0), ("missing-digest", 2), ("two-wheels", 2),
                                ("wrong-name", 2), ("bad-digest", 1), ("symlink-wheel", 2), ("missing-directory", 2),
                                ("install", 17), ("check", 23)):
            with self.subTest(stage=stage), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                prebuilt = root / "prebuilt"
                prebuilt.mkdir()
                payload = b"synthetic wheel\n"
                (prebuilt / wheel_name).write_bytes(payload)
                digest = hashlib.sha256(payload).hexdigest()
                described = wheel_name
                if stage == "wrong-name":
                    described = "other-0.0.0-cp314-cp314-linux_x86_64.whl"
                if stage == "bad-digest":
                    digest = "f" * 64
                if stage != "missing-digest":
                    (prebuilt / "ptg2-address-canon-wheel.sha256").write_text(f"{digest}  {described}\n")
                if stage == "two-wheels":
                    (prebuilt / "second-0.0.0-cp314-cp314-linux_x86_64.whl").write_bytes(payload)
                if stage == "symlink-wheel":
                    (prebuilt / wheel_name).unlink()
                    (prebuilt / "elsewhere.whl").write_bytes(payload)
                    (prebuilt / wheel_name).symlink_to(prebuilt / "elsewhere.whl")
                    (prebuilt / "elsewhere.whl").rename(root / "elsewhere.whl")
                    (prebuilt / wheel_name).unlink()
                    (prebuilt / wheel_name).symlink_to(root / "elsewhere.whl")
                log = root / "calls"
                result = bash_script(input=reuse_script, text=True, capture_output=True, timeout=10,
                                        env={**os.environ, "CI_ROOT": str(ROOT), "SOURCE_ROOT": str(root),
                                             "CALL_LOG": str(log), "FAIL_STAGE": stage,
                                             "CI_RUST_BINARIES": (str(root / "absent") if stage == "missing-directory"
                                                                  else "prebuilt" if stage == "relative-ok" else str(prebuilt))})
                self.assertEqual(result.returncode, expected, result.stderr)
                phases = re.findall(r"CI_PHASE end name=([a-z-]+) elapsed_seconds=\d+ exit_code=(\d+)", result.stdout)
                calls = log.read_text().splitlines() if log.exists() else []
                if expected == 0 or stage in {"install", "check"}:
                    self.assertEqual(phases, [("rust-wheel-reuse", "0"), ("rust-wheel-install", str(expected))])
                    self.assertEqual(len(calls), 1 if stage == "install" else 2)
                    self.assertTrue(calls[0].startswith("uv\t--no-config pip install --python "))
                    self.assertIn(" --no-build --no-deps --reinstall ", calls[0])
                    # A relative CI_RUST_BINARIES resolves against the source root before the digest check.
                    self.assertTrue(calls[0].endswith(f"{prebuilt.resolve()}/{wheel_name}"))
                    if stage != "install":
                        self.assertTrue(calls[1].startswith("uv\t--no-config pip check --python "))
                    self.assertEqual(set(root.iterdir()), {prebuilt, log})
                    self.assertEqual((prebuilt / wheel_name).read_bytes(), payload)
                else:
                    self.assertEqual(phases, [("rust-wheel-reuse", str(expected))])
                    self.assertEqual(calls, [])


    def test_postgres_block_placements_resolve_to_registry_shards_and_keep_coarse_lanes(self):
        table = re.search(r"postgres_block_lane\(\) \{\n  case \"\$1\" in\n(.*?)\n    \*\) return 1 ;;", CHECK_FUNCTIONS, re.DOTALL)
        self.assertIsNotNone(table)
        placements = dict(re.findall(r"^\s+([a-z0-9-]+)\) printf '([a-z0-9-]+)\\n' ;;$", table[1], re.MULTILINE))
        self.assertEqual(len(placements), table[1].count(";;"))
        self.assertTrue(placements)
        lanes = {f"registry-{index}" for index in range(48)} | {
            "core-services", "core-imports", "core-imports-2", "core-snapshots", "core-snapshots-2", "core-ptg",
            "directory-source", "directory-storage", "directory-address", "profile-storage", "profile-publication"}
        self.assertTrue(set(placements.values()) <= lanes, placements)
        homes = {"cms-npd-candidates": "directory-source-2", "custom-import-snapshot-storage-0": "core-snapshots-2",
                 "custom-import-snapshot-storage-1": "core-snapshots-2",
                 "control-imports": "profile-storage", "custom-import-provider-query": "core-imports-2",
                 "uhc-flex-rooted-graph": "directory-source-2", "profile-publication-suites": "profile-publication",
                 "custom-import-verification": "core-snapshots-2", "custom-import-family": "core-snapshots",
                 "custom-import-installed": "core-snapshots", "cms-npd-admission": "directory-source",
                 "custom-import-build": "core-imports", "custom-import-capture": "core-services",
                 "profile-prepared-doctors-ranges": "profile-publication", "organization-partition-v4": "directory-address",
                 "profile-prepared-doctors-cancellation": "profile-publication", "semantic-proof-v3": "directory-address",
                 "profile-initial-publication": "profile-publication",
                 "profile-initial-ordinary-commit": "profile-publication",
                 "profile-initial-ordinary-rollback": "profile-publication",
                 "profile-initial-ordinary-reader": "profile-publication",
                 "directory-retirement-0": "directory-source", "directory-retirement-1": "directory-source"}
        self.assertEqual(set(placements), set(homes))
        self.assertEqual(len(set(placements.values())), len(placements), "one block per receiving shard")
        self.assertTrue(all(target != home for home, target in ((homes[block], placements[block]) for block in homes)))
        script = CHECK_FUNCTIONS + "\npostgres_block_runs \"$LANE\" \"$HOME_LANE\" \"$BLOCK\"\n"

        def runs(lane, home, block):
            result = bash_script(input=script, text=True, capture_output=True, timeout=10,
                                    env={**os.environ, "CI_ROOT": str(ROOT), "SOURCE_ROOT": str(ROOT),
                                         "LANE": lane, "HOME_LANE": home, "BLOCK": block})
            self.assertIn(result.returncode, (0, 1), result.stderr)
            return result.returncode == 0

        for block, home in homes.items():
            with self.subTest(block=block):
                target = placements[block]
                self.assertTrue(runs(target, home, block))
                self.assertTrue(runs("all", home, block))
                self.assertFalse(runs(home, home, block))
                self.assertFalse(runs("directory-storage", home, block))
        with self.subTest(block="unplaced"):
            self.assertTrue(runs("core-ptg", "core-ptg", "unplaced-block"))
            self.assertTrue(runs("all", "core-ptg", "unplaced-block"))
            self.assertFalse(runs("registry-4", "core-ptg", "unplaced-block"))


    def test_registry_shards_dispatch_reassigned_blocks_after_registry_tests(self):
        script = CHECK_FUNCTIONS + r"""
install_python_dependencies() { :; }
prepare_debug_rust_binaries() { :; }
wait_for_service() { :; }
prepare_postgres() { :; }
install_address_canon_wheel() { printf 'wheel\n' >> "$CALL_LOG"; }
require_base_sha() { COVERAGE_BASE_SHA=synthetic; }
run_network_registry_postgres() { printf 'registry\t%s\n' "$*" >> "$CALL_LOG"; }
run_core_postgres() { printf 'core\t%s\n' "$*" >> "$CALL_LOG"; }
run_provider_directory_postgres() { printf 'directory\t%s\n' "$*" >> "$CALL_LOG"; }
run_provider_profile_postgres() { printf 'profile\t%s\n' "$*" >> "$CALL_LOG"; }
timeout() { :; }
run_postgres "$ROUTE_LANE"
"""
        dsn = "postgresql://postgres:postgres@127.0.0.1:5432/ptg2_v3_lifecycle_test_ci_runner"
        expected_by_lane = {
            "registry-3": ["registry\t3", f"core\t{dsn} registry-3", f"directory\t{dsn} registry-3",
                           f"profile\t{dsn} registry-3"],
            "registry-47": ["registry\t47", f"core\t{dsn} registry-47", f"directory\t{dsn} registry-47",
                            f"profile\t{dsn} registry-47"],
            "core-services": ["wheel", f"core\t{dsn} core-services"],
            "core-services-2": [f"core\t{dsn} core-services-2"],
            "core-imports": [f"core\t{dsn} core-imports"],
            "directory-source": ["wheel", f"directory\t{dsn} directory-source"],
            "directory-source-2": ["wheel", f"directory\t{dsn} directory-source-2"],
            "directory-address": ["wheel", f"directory\t{dsn} directory-address"],
            "directory-storage": [f"directory\t{dsn} directory-storage"],
            "profile-storage": [f"profile\t{dsn} profile-storage"],
            "profile-publication": ["wheel", f"profile\t{dsn} profile-publication"],
            "provider-directory": ["wheel", f"directory\t{dsn}"],
            "provider-profile": ["wheel", f"profile\t{dsn}"],
            "core": ["registry\t", f"core\t{dsn}"],
        }
        for lane, expected in expected_by_lane.items():
            with self.subTest(lane=lane), tempfile.TemporaryDirectory() as temporary:
                log = Path(temporary) / "calls"
                result = bash_script(input=script, text=True, capture_output=True, timeout=10,
                                        env={**os.environ, "CI_ROOT": str(ROOT), "SOURCE_ROOT": str(ROOT),
                                             "CI_DEPS_READY": "1", "ROUTE_LANE": lane, "CALL_LOG": str(log),
                                             "RUNNER_TEMP": temporary, "COVERAGE_FILE": str(Path(temporary) / "cov")})
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(log.read_text().splitlines(), expected)
                self.assertRegex(result.stdout, r"CI_PHASE end name=postgres-tests elapsed_seconds=\d+ exit_code=0")


if __name__ == "__main__":
    unittest.main()

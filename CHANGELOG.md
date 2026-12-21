<!--
SPDX-FileCopyrightText: 2026 Genome Research Ltd.

SPDX-License-Identifier: MIT
-->

# Changelog

## tol-sdk `5.0.2`

21-12-2026

- /logout endpoint now handles clearing keycloak session
- Added new OIDC_LOGOUT_URL

## tol-sdk `5.0.1`

17-12-2026

- Only convert latest genomescope/smudgeplot image set

## tol-sdk `5.0.0`

15-12-2026

- The ability to have Boards on any app
- Move portaldb location
- Remove tol.sources.portal
- Added .env.dev.template

## tol-sdk `4.4.0`

09-12-2026

- Add `tol env` command

## tol-sdk `4.3.0`

07-12-2026

- Add TolqcDatasetToElasticDatasetConverter
- Better detection of dict attributes in ElasticDataSource

## tol-sdk `4.2.0`

30-11-2026

- Add description and default_roles columns to WebApp model

## tol-sdk `4.1.4`

26-11-2026

- Better handle task waiting with backoffs in ElasticDataSource

## tol-sdk `4.1.3`

24-11-2026

- Fixed bug: Discrepancy with provenance fields when in filter and not in requested_fields

## tol-sdk `4.1.2`

19-11-2026

- Updated GoatDataSource to use v3 api and cursor paging behind the scenes

## tol-sdk `4.1.1`

10-11-2026

- Corrected MLWH study IDs
- Pull in more conservation data from GoaT

## tol-sdk `4.1.0`

05-11-2026

- Added new runtime field functions:
  - `if`
  - `min`
  - `max`
  - `concatenate`
- Added system tests for runtime fields

## tol-sdk `4.0.0`

04-11-2026

- Runtime fields are now no longer coupled to Elastic.  
  Because of this, every runtime field definition in the database now requires its return type
  to be specified.
- Added integration test for PrefectDataSource
- Added tol.sources.api()
- Added ability to specify datasource kwargs as camelcase in db

## tol-sdk `3.0.3`

- Add ENA read_experiment and analysis types, sequencing and assembly provenance relationships

## tol-sdk `3.0.2`

22-10-2026

- Improving download efficiency by refactoring __getattribute__,
_convert_data_dict_to_data_object and __make_dates
- Make ElasticDataSource updates/upserts more resilient to errors

## tol-sdk `3.0.1`

19-10-2026

- Tweaks to GAP flows
- SqlDatasource GroupStatter now works with multi-hops

## tol-sdk `3.0.0`

14-10-2026

- Allow configuration on boards, views, and zones
- Update integration tests to support provenance

## tol-sdk `2.11.0`

16-10-2026

- Deal with merged taxon IDs from GoaT
- Added keycloak_registration option to db_auth_blueprint
- Fixed bugs arising from provenance release

## tol-sdk `2.10.0`

08-10-2026

- Added case_insensitive and match_anywhere options to filters

## tol-sdk `2.9.1`

07-10-2026

- Avoid divide by zero error in Grit converter
- Added tol.sources.rabbitmq()
- Use APP_NAME instead of RABBITMQ_APP_NAME

## tol-sdk `2.9.0`

06-10-2026

- Rabbitmq Datasource
- Handler ABC
- Consumer ABC
- Email Sender class

## tol-sdk `2.8.1`

23-09-2026

- Minor changes to converters

## tol-sdk `2.8.0`

21-09-2026

- Added OpenCitations lookup and filtering by DOI and PubMed IDs
- Added paginated OpenCitations list access for PubMed ID lookup

## tol-sdk `2.7.0`

17-09-2026

- Add quasar() source
- Add support for direct and via-api versions of datasources
- Add assembly_span from GoaT

## tol-sdk `2.6.0`

15-09-2026

- Support new QC relationships in ToLQC converters

## tol-sdk `2.5.2`

10-09-2026

- Added `SetRelationshipAction` to set (or clear, via a null `related_id`) a to-one relationship on one or more objects
- Corrected issues with enriched provenanced fields
- Corrected bug with [] field selectors
- Make specimen a proper relationship from tissue_prep

## tol-sdk `2.5.1`

02-09-2026

- Ensure enriching works when the id field is a provenance field

## tol-sdk `2.5.0`

01-09-2026

- Added `exempt_taxon_ids` to GoaT validator config to allow for taxon ID 32644 to pass validation
- Added GAP workflow converters

## tol-sdk `2.4.9`

24-08-2026

- Added filterPassThrough on zones
- Split out relationship and attribute translation

## tol-sdk `2.4.8`

12-08-2026

- Corrections to provenanced fields return types

## tol-sdk `2.4.7`

07-08-2026

- Add filter_exclude_incoming to component and zone
- Add advanced translations to zone

## tol-sdk `2.4.6`

06-08-2026

- Add filter_exclude_incoming to component and zone
- Add advanced translations to zone

## tol-sdk `2.4.5`

04-08-2026

- Made location fields have same names from different sources
- Allow provenance fields to be specified in filters, e.g. relation[source].id

## tol-sdk `2.4.4`

02-08-2026

- Don't allow nulls through certain converters

## tol-sdk `2.4.3`

28-07-2026

- Added an OpenCitations datasource for metadata lookups

## tol-sdk `2.4.2`

28-07-2026

- Added source_order to attribute_metadata
- Added an OpenCitations datasource for metadata lookups

## tol-sdk `2.4.1`

17-07-2026

- Allow a version string to be passed in to ElasticDataSource.summarise()

## tol-sdk `2.4.0`

10-07-2026

- Added provenance to elastic upsert calls
- Added source order to runtime_fields
- Allow to-one relationships and attributes to optionally support provenance

## tol-sdk `2.3.5`

06-07-2026

- Added the following fields to GritIssueToElasticCurationConverter:
  - `grit_treeval_hic_map_link`
  - `grit_treeval_kmer_spectra_link`
  - `grit_treeval_jbrowse_link`
  - `grit_jira_issue_id`

## tol-sdk `2.3.4`

01-07-2026

- Added unit tests for the STS to CASM Benchling converter and enhanced `object_map` handling

## tol-sdk `2.3.3`

25-06-2026

- Added `name`, `email` and `workplace` columns to the default UserMixin class

## tol-sdk `2.3.2`

23-06-2026

- Enhance DummyDataSource
- Better errors when running pipelines
- Re-add the `grit_treeval`, `grit_treeval_data` and `grit_contamination` fields
  extracted by GritIssueToElasticCurationConverter

## tol-sdk `2.3.1`

22-06-2026

- Fix bug in GritIssueToElasticCurationConverter

## tol-sdk `2.3.0`

22-06-2026

- Added POST `add-entity` endpoint to `board_bp`
- Added POST `create-board` endpoint to `board_bp`
- Added DELETE `delete-entity` endpoint to `board_bp`
- Added PATCH `reorder` endpoint to `board_bp`
- Added GET `get-entity` endpoint to `board_bp`
- Added POST `copy` endpoint to `board_bp`
- Added more security to `board_bp` endpoints
- Added `upsert_batch` to allow for sessioned re-ordering of board entities.
- Added ability for `warden` role to bypass user needing to be owner requirements to edit boards & board entities.
- GritIssueToElasticCurationConverter now also extracts the following fields:
  - grit_treeval_jbrowse
  - grit_treeval_jb_server
  - grit_treeval_jb_scaffold
  - grit_treeval_start
  - grit_treeval_btk_pr
  - grit_treeval_btk_hp
  - grit_treeval_higlass
  - grit_treeval_hic_plot
  - grit_treeval_kmer_plot
  - grit_treeval_taxon_id
  - grit_treeval_hap1_analysis
  - grit_treeval_hap2_analysis
  - grit_treeval_merged_analysis
  - grit_contamination_total_removed
  - grit_contamination_total_removed_percent
  - grit_contamination_count_removed
  - grit_contamination_count_removed_percent
  - grit_contamination_largest_removed
  - grit_contamination_is_abnormal
- GritIssueToElasticCurationConverter now no longer exposes the following fields:
  - grit_treeval_data
  - grit_treeval
  - grit_contamination

## tol-sdk `2.2.2`

09-06-2026

- Bug fixes for the SGP STS -> Benchling flow converter

## tol-sdk `2.2.1`

09-06-2026

- Added ElasticSampleToElasticExtractionContainerUpdateConverter

## tol-sdk `2.2.0`

04-06-2026

- Reorganised action folder to avoid import dependencies
- Use tolid field rather than sample_id in GRIT issue converter

## tol-sdk `2.1.12`

28-05-2026

- Added all TUM functionality (used to be in a standalone flow)

## tol-sdk `2.1.11`

26-05-2026

- Updated SGP STS -> Benchling flow converter to handle the new SGP data structure

## tol-sdk `2.1.10`

18-05-2026

- Fixed pipeline_id being None during revalidation

## tol-sdk `2.1.9`

13-05-2026

- Deal with stats not being present in data loaders

## tol-sdk `2.1.8`

13-05-2026

- Add "recent" stat

## tol-sdk `2.1.7`

07-05-2026

- Allow DataLoaders to use requested_fields

## tol-sdk `2.1.6`

06-05-2026

- Add study as top level object
- Add location path and tube position to containers from Benchling
- JSON to Elastic converter for Genome Notes

## tol-sdk `2.1.5`

29-04-2026

- Exclude non-ToL curations in the converter
- Fix for SqlDatasource filtering two or more levels deep

## tol-sdk `2.1.4`

29-04-2026

- Allow Elastic get_stats to work with related attributes

## tol-sdk `2.1.3`

27-04-2026

- Add cardinality metadata to SqlDataSource
- Add mock containers for LRES DNA extractions

## tol-sdk `2.1.2`

21-04-2026

- Added Config dataclass to all converters

## tol-sdk `2.1.1`

21-04-2026

- Fixed actions by passing user_id as a default parameter to local actions,
  this is required for status actions and audits of which user ran a local
  action

## tol-sdk `2.1.0`

20-04-2026

- Added the `:aggregations` endpoint to replace the previous one by the same name,
  which is now `:aggregations_legacy`. It uses its own config, rather than echoing the request
  to Elastic as before.

## tol-sdk `2.0.10`

16-04-2026

- Added MultipleConverter to chain multiple converters in a pipeline step
- Added PipelineUtils to better reuse standard converter/validator instantiation
- Added a Config to Treeofsex converter
- Added changelog file to track tol-sdk version updates and changes
- Changed SetStatusAction class to handle user_id and error when missing params

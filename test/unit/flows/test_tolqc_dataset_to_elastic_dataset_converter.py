# SPDX-FileCopyrightText: 2026 Genome Research Ltd.
#
# SPDX-License-Identifier: MIT

from datetime import datetime
from unittest import (TestCase)

from tol.core import (
    DataObject,
    DataSource,
    core_data_object
)
from tol.core.operator import Relational
from tol.core.relationship import RelationshipConfig
from tol.flows.converters import (
    TolqcDatasetToElasticDatasetConverter
)


class _MockDataSourceRelational(DataSource, Relational):

    @property
    def supported_types(self):
        return [
            'dataset', 'data_assn', 'data', 'sample', 'specimen', 'species',
            'genomescope_metrics', 'smudgeplot_metrics', 'folder',
            'folder_location', 'dataset_status', 'dataset_status_type'
        ]

    @property
    def attribute_types(self):
        raise NotImplementedError()

    @property
    def relationship_config(self):
        rc_dataset = RelationshipConfig()
        rc_dataset.to_many = {
            'data_assn': 'data_assn',
            'genomescope_metrics': 'genomescope_metrics',
            'smudgeplot_metrics': 'smudgeplot_metrics'
        }
        rc_dataset.to_one = {
            'dataset_status': 'dataset_status'
        }

        rc_data_assn = RelationshipConfig()
        rc_data_assn.to_one = {
            'data': 'data'
        }

        rc_data = RelationshipConfig()
        rc_data.to_one = {
            'sample': 'sample'
        }

        rc_sample = RelationshipConfig()
        rc_sample.to_one = {
            'specimen': 'specimen'
        }

        rc_specimen = RelationshipConfig()
        rc_specimen.to_one = {
            'species': 'species'
        }

        rc_metrics = RelationshipConfig()
        rc_metrics.to_one = {
            'folder': 'folder'
        }

        rc_folder = RelationshipConfig()
        rc_folder.to_one = {
            'folder_location': 'folder_location'
        }
        rc_dataset_status = RelationshipConfig()
        rc_dataset_status.to_one = {
            'dataset_status_type': 'dataset_status_type'
        }

        return {'dataset': rc_dataset,
                'data_assn': rc_data_assn,
                'data': rc_data,
                'sample': rc_sample,
                'specimen': rc_specimen,
                'genomescope_metrics': rc_metrics,
                'smudgeplot_metrics': rc_metrics,
                'folder': rc_folder,
                'dataset_status': rc_dataset_status}

    def get_to_one_relation(
        self,
        source: DataObject,
        relationship_name: str
    ):
        return None

    def get_to_many_relations(
        self,
        source: DataObject,
        relationship_name: str
    ):
        return []


class _MockDataSource(DataSource, Relational):

    @property
    def supported_types(self):
        return ['dataset', 'species']

    @property
    def attribute_types(self):
        raise NotImplementedError()

    @property
    def relationship_config(self):
        rc_dataset = RelationshipConfig()
        rc_dataset.to_one = {
            'species': 'species'
        }
        return {'dataset': rc_dataset}

    def get_to_one_relation(
        self,
        source: DataObject,
        relationship_name: str
    ):
        return None

    def get_to_many_relations(
        self
    ):
        raise NotImplementedError()


class TestTolqcDatasetToElasticDatasetConverter(TestCase):
    def test_convert(self):

        source = _MockDataSourceRelational(config={})
        destination = _MockDataSource(config={})
        core_data_object(source)
        core_data_object(destination)
        converter = TolqcDatasetToElasticDatasetConverter(
            data_object_factory=destination.data_object_factory,
            config=TolqcDatasetToElasticDatasetConverter.Config()
        )

        CoreDataObject = source.data_object_factory # noqa N806

        # with no relationships
        obj1 = CoreDataObject(
            id_='dataset1_id',
            type_='dataset',
            attributes={}
        )

        # with dataset.data_assn.data.sample.specimen.species
        # nested relationship
        species1 = CoreDataObject(
            id_='species1_id',
            type_='species',
            attributes={
                'taxon_id': '1234'
            }
        )

        specimen1 = CoreDataObject(
            id_='specimen1_id',
            type_='specimen',
            attributes={},
            to_one={'species': species1}
        )

        sample1 = CoreDataObject(
            id_='sample1_id',
            type_='sample',
            attributes={},
            to_one={'specimen': specimen1}
        )

        data1 = CoreDataObject(
            id_='data1_id',
            type_='data',
            attributes={},
            to_one={'sample': sample1}
        )

        data_assn1 = CoreDataObject(
            id_='data_assn1_id',
            type_='data_assn',
            attributes={},
            to_one={'data': data1}
        )

        obj2 = CoreDataObject(
            id_='dataset2_id',
            type_='dataset',
            attributes={},
            to_many={'data_assn': [data_assn1]}
        )

        # with dataset.genomescope_metrics.folder.folder_location
        # nested relationship
        folder_location1 = CoreDataObject(
            id_='folder_location1_id',
            type_='folder_location',
            attributes={'uri_prefix': 's3://test-bucket'}
        )

        folder1 = CoreDataObject(
            id_='folder1_id',
            type_='folder',
            attributes={
                'image_file_list': [
                    {'file': 'file1', 'caption': 'caption1'},
                    {'file': 'file2', 'caption': 'caption2'}
                ]
            },
            to_one={'folder_location': folder_location1}
        )

        genomescope_metrics1 = CoreDataObject(
            id_='genomescope_metrics1_id',
            type_='genomescope_metrics',
            attributes={
                'modified_at': datetime(2024, 1, 1)
            },
            to_one={'folder': folder1}
        )

        folder3 = CoreDataObject(
            id_='folder3_id',
            type_='folder',
            attributes={
                'image_file_list': [
                    {'file': 'file4', 'caption': 'caption4'},
                    {'file': 'file5', 'caption': 'caption5'}
                ]
            },
            to_one={'folder_location': folder_location1}
        )

        genomescope_metrics2 = CoreDataObject(
            id_='genomescope_metrics2_id',
            type_='genomescope_metrics',
            attributes={
                'modified_at': datetime(2024, 1, 2)
            },
            to_one={'folder': folder3}
        )

        genomescope_metrics3 = CoreDataObject(
            id_='genomescope_metrics3_id',
            type_='genomescope_metrics',
            attributes={
                'modified_at': datetime(2024, 1, 3)
            }
        )

        obj3 = CoreDataObject(
            id_='dataset3_id',
            type_='dataset',
            attributes={},
            to_many={
                'genomescope_metrics': [
                    genomescope_metrics1,
                    genomescope_metrics2,
                    genomescope_metrics3,
                ]
            }
        )

        # with dataset.smudgeplot_metrics.folder.folder_location
        # nested relationship
        folder2 = CoreDataObject(
            id_='folder2_id',
            type_='folder',
            attributes={
                'image_file_list': [
                    {'file': 'file3'}
                ]
            },
            to_one={'folder_location': folder_location1}
        )

        smudgeplot_metrics1 = CoreDataObject(
            id_='smudgeplot_metrics1_id',
            type_='smudgeplot_metrics',
            attributes={
                'modified_at': datetime(2024, 1, 1)
            },
            to_one={'folder': folder2}
        )

        obj4 = CoreDataObject(
            id_='dataset4_id',
            type_='dataset',
            attributes={},
            to_many={'smudgeplot_metrics': [smudgeplot_metrics1]}
        )

        # with dataset.dataset_status.dataset_status_type
        # nested relationship
        dataset_status_type1 = CoreDataObject(
            id_='curated',
            type_='dataset_status_type',
            attributes={}
        )

        dataset_status1 = CoreDataObject(
            id_='dataset_status1_id',
            type_='dataset_status',
            attributes={},
            to_one={'dataset_status_type': dataset_status_type1}
        )

        obj5 = CoreDataObject(
            id_='dataset5_id',
            type_='dataset',
            attributes={},
            to_one={'dataset_status': dataset_status1}
        )

        # testing
        # with no relationships
        converteds = converter.convert(obj1)
        ret1 = next(converteds)
        self.assertEqual('dataset1_id', ret1.id)
        self.assertEqual('dataset', ret1.type)
        self.assertEqual(ret1.attributes, {})
        assert ret1.species is None

        with self.assertRaises(StopIteration):
            next(converteds)

        # with dataset.data_assn.data.sample.specimen.species relationship
        converteds = converter.convert(obj2)
        ret2 = next(converteds)
        self.assertEqual('dataset2_id', ret2.id)
        self.assertEqual('dataset', ret2.type)
        self.assertEqual(ret2.attributes, {})
        assert ret2.species.id == '1234'

        with self.assertRaises(StopIteration):
            next(converteds)

        # with dataset.genomescope_metrics.folder.folder_location relationship
        converteds = converter.convert(obj3)
        ret3 = next(converteds)
        self.assertEqual('dataset3_id', ret3.id)
        self.assertEqual('dataset', ret3.type)
        self.assertEqual(ret3.attributes, {
            'genomescope_images': [
                {
                    'url': 'https://test-bucket.cog.sanger.ac.uk/folder3_id/file4',
                    'caption': 'caption4'
                },
                {
                    'url': 'https://test-bucket.cog.sanger.ac.uk/folder3_id/file5',
                    'caption': 'caption5'
                }
            ],
        })
        assert ret3.species is None

        with self.assertRaises(StopIteration):
            next(converteds)

        # with dataset.smudgeplot_metrics.folder.folder_location relationship
        converteds = converter.convert(obj4)
        ret4 = next(converteds)
        self.assertEqual('dataset4_id', ret4.id)
        self.assertEqual('dataset', ret4.type)
        self.assertEqual(ret4.attributes, {
            'smudgeplot_images': [
                {
                    'url': 'https://test-bucket.cog.sanger.ac.uk/folder2_id/file3',
                    'caption': None
                }
            ],
        })

        with self.assertRaises(StopIteration):
            next(converteds)

        # with dataset.dataset_status.dataset_status_type relationship
        converteds = converter.convert(obj5)
        ret5 = next(converteds)
        self.assertEqual('dataset5_id', ret5.id)
        self.assertEqual('dataset', ret5.type)
        self.assertEqual(ret5.attributes, {'status': 'curated'})
        assert ret5.species is None

        with self.assertRaises(StopIteration):
            next(converteds)

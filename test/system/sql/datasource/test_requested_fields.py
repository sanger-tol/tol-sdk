# SPDX-FileCopyrightText: 2025 Genome Research Ltd.
#
# SPDX-License-Identifier: MIT

import os

from tol.api_client.view import DefaultView
from tol.core import DataObject, ReqFieldsTree, core_data_object
from tol.sql import create_sql_datasource

from .. import models


DB_URI = os.environ['DB_URI']


class TestRequestedFields:
    """
    Specifying a `requested_fields` kwarg on the various operations
    within `SqlDataSource` fetches only those fields.

    Fails to test that unrequested fields are not fetched!
    """

    def test_get_one_with_requested_collection(self, session_factory, models_list):
        """A detail query can eagerly load multiple related collection rows."""
        session = session_factory()
        session.add(models.R1(id_override='parent'))
        session.add_all([
            models.R3(id='child-a', ur_r1_id='parent', another_string='first'),
            models.R3(id='child-b', ur_r1_id='parent', another_string='second'),
        ])
        session.commit()
        session.close()

        sql_ds = create_sql_datasource(models_list, DB_URI)
        core_data_object(sql_ds)

        result = sql_ds.get_one('r1', 'parent', requested_fields=['r3_plz.another_string'])

        assert result is not None
        assert result.id == 'parent'
        assert {child.another_string for child in result.r3_plz} == {'first', 'second'}

    def test_single(self, session_factory, models_list):
        """Without relationships"""

        # add the objects
        session = session_factory()
        ids = list('abc')
        for i, id_ in enumerate(ids):
            session.add(
                models.B(
                    id_override=id_,
                    int_column=i,
                    another_string='exclude me!',
                )
            )
        session.commit()
        session.close()

        # create the sql datasource (with default type function)
        sql_ds = create_sql_datasource(models_list, DB_URI)
        core_data_object(sql_ds)

        def __assert_requested(iter_b: list[DataObject]) -> None:
            for i, (b, letter) in enumerate(zip(iter_b, 'abc')):
                # requested fields are there
                assert b.id == letter
                assert b.int_column == i
                assert b.another_string is None

        def __assert_requested_view(iter_b: list[DataObject]) -> None:
            view = DefaultView(
                requested_tree=ReqFieldsTree(
                    'b',
                    sql_ds,
                    requested_fields=['int_column'],
                )
            )
            dumped = view.dump_bulk(iter_b)['data']

            for i, (b, letter) in enumerate(zip(dumped, 'abc', strict=True)):
                # requested fields are there
                assert b['id'] == letter
                assert b['attributes']['int_column'] == i
                assert b['attributes'].get('another_string') is None

        # `get_list()`
        rft_b = ReqFieldsTree(
            'b',
            sql_ds,
            requested_fields=['int_column'],
        )
        iter_b = list(
            sql_ds.get_list('b', requested_tree=rft_b),
        )
        __assert_requested(iter_b)
        __assert_requested_view(iter_b)

        # `get_list_page()`
        page_b, count_b = sql_ds.get_list_page('b', 1, requested_tree=rft_b)
        page_b = list(page_b)

        assert count_b == 3
        __assert_requested(page_b)
        __assert_requested_view(page_b)

    def test_relations(self, session_factory, models_list):
        """With relationships"""

        # add the objects
        session = session_factory()
        session.add(
            models.R2(
                id='something comforting',
                funny_string='yes',
            )
        )
        session.add(
            models.R1(
                id_override='idk',
                r2_foreign_key='something comforting',
            )
        )
        session.add(
            models.R3(
                id='neither',
                another_string='look to the sky',
                ur_r1_id='idk',
            )
        )
        session.commit()
        session.close()

        # create the sql datasource (with default type function)
        sql_ds = create_sql_datasource(models_list, DB_URI)
        core_data_object(sql_ds)

        def __assert_requested(iter_r3: list[DataObject]) -> None:
            r3 = iter_r3[0]

            # meant to be there
            assert r3.id == 'neither'
            assert 'funny_r1' in r3._to_one_objects
            assert r3.funny_r1.id == 'idk'
            assert 'r2_d2' in r3.funny_r1._to_one_objects
            assert r3.funny_r1.r2_d2.id == 'something comforting'
            assert r3.funny_r1.r2_d2.funny_string == 'yes'

        def __assert_requested_view(iter_r3: list[DataObject]) -> None:
            view = DefaultView(
                requested_tree=ReqFieldsTree(
                    'r3',
                    sql_ds,
                    ['funny_r1.r2_d2.funny_string'],
                ),
            )
            dumped = view.dump_bulk(iter_r3)
            included = {(x['type'], x['id']): x for x in dumped['included']}

            assert len(dumped['data']) == 1
            dumped_r3 = dumped['data'][0]

            # meant to be there
            assert dumped_r3['id'] == 'neither'
            assert dumped_r3['relationships']['funny_r1']['data'] == {'type': 'r1', 'id': 'idk'}
            dumped_r1 = included['r1', 'idk']
            assert dumped_r1['id'] == 'idk'
            assert dumped_r1['relationships']['r2_d2']['data'] == {
                'type': 'r2',
                'id': 'something comforting',
            }
            dumped_r2 = included['r2', 'something comforting']
            assert dumped_r2['id'] == 'something comforting'
            assert dumped_r2['attributes']['funny_string'] == 'yes'

        rft_r3 = ReqFieldsTree(
            'r3',
            sql_ds,
            requested_fields=['funny_r1.r2_d2.funny_string'],
        )
        iter_r3 = list(
            sql_ds.get_list('r3', requested_tree=rft_r3),
        )
        __assert_requested(iter_r3)
        __assert_requested_view(iter_r3)

        # `get_list_page()`
        page_r3, count_r3 = sql_ds.get_list_page('r3', 1, requested_tree=rft_r3)
        page_r3 = list(page_r3)

        assert count_r3 == 1
        __assert_requested(page_r3)
        __assert_requested_view(page_r3)

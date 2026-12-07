from unittest import mock

from django.urls import reverse

from nectar_dashboard.rcallocation import checkers
from nectar_dashboard.rcallocation import models
from nectar_dashboard.rcallocation.tests import base
from nectar_dashboard.rcallocation.tests import common
from nectar_dashboard.rcallocation.tests import factories


def mock_get_user(self):
    mock_user = mock.Mock()
    return mock_user


@mock.patch(
    'nectar_dashboard.rcallocation.views.BaseAllocationView.get_user',
    new=mock_get_user,
)
class ApproverRequestTestCase(base.BaseApproverTestCase):
    def test_edit_allocation_note_request(self):
        allocation = factories.AllocationFactory.create(
            contact_email=self.user.name
        )
        initial_state = common.allocation_to_dict(
            models.AllocationRequest.objects.get(pk=allocation.pk)
        )
        self.assertTrue(allocation.notes is None)

        url = reverse(
            'horizon:allocation:requests:edit_notes', args=(allocation.id,)
        )
        response = self.client.get(url)
        self.assertStatusCode(response, 200)

        form = {'id': allocation.id, 'notes': "This is a note"}
        response = self.client.post(url, form)

        # Check to make sure we were redirected back to (admin)
        # allocation view
        self.assertStatusCode(response, 302)
        self.assertEqual(
            reverse(
                'horizon:allocation:requests:allocation_view',
                args=(allocation.id,),
            ),
            response.get('location'),
        )

        model = models.AllocationRequest.objects.get(
            project_description=allocation.project_description,
            parent_request_id=None,
        )
        self.assertEqual("This is a note", model.notes)
        model_state = common.allocation_to_dict(model)
        old_notes = initial_state.pop('notes')
        new_notes = model_state.pop('notes')
        self.assertIsNone(old_notes)
        self.assertEqual("This is a note", new_notes)

        self.maxDiff = None
        self.assertEqual(
            initial_state,
            model_state,
            msg="allocation fields changed unexpectedly",
        )

    @mock.patch(
        'nectar_dashboard.rcallocation.notifier.FreshdeskNotifier',
        new=base.FAKE_FD_NOTIFIER_CLASS,
    )
    def test_approve_request(self):
        base.FAKE_FD_NOTIFIER.send_email.reset_mock()

        # Prep a record in 'E' state
        model, form = common.request_allocation(user=self.user)
        form['ignore_warnings'] = True
        response = self.client.post(
            reverse('horizon:allocation:request:request'), form
        )
        self.assertStatusCode(response, 302)
        self.assertTrue(
            response.get('location').endswith(
                reverse('horizon:allocation:user_requests:index')
            ),
            msg="incorrect redirect location",
        )
        allocation = models.AllocationRequest.objects.get(
            project_description=form['project_description'],
            parent_request_id=None,
        )
        self.assertEqual('E', allocation.status)

        budget = models.Quota.objects.get(
            group__allocation=allocation, resource__quota_name='budget'
        )
        self.assertEqual(0, budget.quota)
        requested_budget = budget.requested_quota

        # Check we can get the approval page
        url = reverse(
            'horizon:allocation:requests:approve_request',
            args=(allocation.id,),
        )
        response = self.client.get(url)
        self.assertStatusCode(response, 200)

        # Rebuild the form ... because the formset ids need to change
        model, form = common.request_allocation(
            user=self.user, model=allocation, approving=True
        )

        # Submit the approval form
        form['associated_site'] = common.get_site('uom').id
        form['is_national'] = True
        form['ignore_warnings'] = True
        response = self.client.post(url, form)
        self.assertStatusCode(response, 302)
        self.assertEqual("../../", response.get('location'))

        allocation = models.AllocationRequest.objects.get(id=allocation.id)
        self.assertEqual('A', allocation.status)

        self.assertEqual(
            1,
            models.AllocationRequest.objects.filter(
                parent_request_id=allocation.id
            ).count(),
        )

        budget = models.Quota.objects.get(
            group__allocation=allocation, resource__quota_name='budget'
        )
        self.assertEqual(requested_budget, budget.quota)

        # Submit the approval again: simulate double approve.
        # This should fail
        response = self.client.post(url, form)
        self.assertStatusCode(response, 400)

        self.assertEqual(
            1,
            models.AllocationRequest.objects.filter(
                parent_request_id=allocation.id
            ).count(),
        )

        base.FAKE_FD_NOTIFIER.send_email.assert_called_once()
        call_kwargs = base.FAKE_FD_NOTIFIER.send_email.mock_calls[0].kwargs
        self.assertEqual("test_user", call_kwargs['email'])
        self.assertEqual(
            f"Allocation request [ARDC][{allocation.project_description}]",
            call_kwargs['subject'],
        )
        # Not checking the expansion of the template body.

    @mock.patch(
        'nectar_dashboard.rcallocation.notifier.FreshdeskNotifier',
        new=base.FAKE_FD_NOTIFIER_CLASS,
    )
    def test_decline_request(self):
        # Prep a record in 'E' state
        model, form = common.request_allocation(user=self.user)
        form['ignore_warnings'] = True
        response = self.client.post(
            reverse('horizon:allocation:request:request'), form
        )
        self.assertStatusCode(response, 302)
        self.assertTrue(
            response.get('location').endswith(
                reverse('horizon:allocation:user_requests:index')
            ),
            msg="incorrect redirect location",
        )
        allocation = models.AllocationRequest.objects.get(
            project_description=form['project_description'],
            parent_request_id=None,
        )
        self.assertEqual('E', allocation.status)

        # Reset send email as we only care if reject email is sent
        # for this test. An email will be triggered from above
        base.FAKE_FD_NOTIFIER.send_email.reset_mock()

        # Check we can get the reject page
        url = reverse(
            'horizon:allocation:requests:reject_request', args=(allocation.id,)
        )
        response = self.client.get(url)
        self.assertStatusCode(response, 200)

        # Rebuild the form ... because the formset ids need to change
        model, form = common.request_allocation(
            user=self.user, model=allocation
        )

        model['status_explanation'] = form['status_explanation'] = 'Not good'

        # Submit the reject form
        form['ignore_warnings'] = True
        response = self.client.post(url, form)
        self.assertStatusCode(response, 302)
        self.assertEqual("../../", response.get('location'))

        allocation = models.AllocationRequest.objects.get(id=allocation.id)
        self.assertEqual('R', allocation.status)

        # Submit the decline again: simulate double decline
        # This should fail
        response = self.client.post(url, form)
        self.assertStatusCode(response, 400)

        self.assertEqual(
            1,
            models.AllocationRequest.objects.filter(
                parent_request_id=allocation.id
            ).count(),
        )

        base.FAKE_FD_NOTIFIER.send_email.assert_called_once()
        call_kwargs = base.FAKE_FD_NOTIFIER.send_email.mock_calls[0].kwargs
        self.assertEqual("test_user", call_kwargs['email'])
        self.assertEqual(
            f"Allocation request [ARDC][{allocation.project_description}]",
            call_kwargs['subject'],
        )
        self.assertIn(
            'in this case your request has been declined', call_kwargs['body']
        )

    def post_arc_request(
        self,
        url_name,
        level=models.AllocationRequest.GREEN,
        **extra_form_values,
    ):
        """Post an approver form for a request with a current ARC grant,
        National unset and the given data classification, without ignoring
        warnings.

        Returns the warning codes shown by the view, empty when the view
        accepted the form without warnings.
        """
        allocation = factories.AllocationFactory.create(
            contact_email=self.user.name,
            national=False,
            data_classification_level=level,
        )
        factories.GrantFactory.create(
            allocation_id=allocation.id,
            grant_type='arc',
            last_year_funded=20000,
        )
        url = reverse(
            f'horizon:allocation:requests:{url_name}', args=(allocation.id,)
        )
        model, form = common.request_allocation(
            user=self.user,
            model=allocation,
            approving=(url_name == 'approve_request'),
        )
        form.update(extra_form_values)
        response = self.client.post(url, form)
        if response.context is None:
            # No page was rendered, so the view must have accepted the
            # form and redirected; anything else is a failure, not "no
            # warnings".
            self.assertStatusCode(response, 302)
            return []
        # Guard against a vacuous pass: the form must have reached the
        # warning checks rather than failing validation.
        self.assertFalse(response.context['form'].errors)
        return [w[0] for w in response.context['warnings']]

    def test_approver_edit_page_does_not_warn_national_not_flagged(self):
        codes = self.post_arc_request('edit_request')
        self.assertNotIn(checkers.NATIONAL_NOT_FLAGGED, codes)

    def test_approve_page_warns_national_not_flagged(self):
        codes = self.post_arc_request(
            'approve_request', associated_site=common.get_site('uom').id
        )
        self.assertIn(checkers.NATIONAL_NOT_FLAGGED, codes)

    def test_approve_page_warns_national_not_flagged_yellow(self):
        codes = self.post_arc_request(
            'approve_request',
            level=models.AllocationRequest.YELLOW,
            associated_site=common.get_site('uom').id,
        )
        self.assertIn(checkers.NATIONAL_NOT_FLAGGED, codes)

    def test_approve_page_does_not_warn_national_not_flagged_orange(self):
        codes = self.post_arc_request(
            'approve_request',
            level=models.AllocationRequest.ORANGE,
            associated_site=common.get_site('uom').id,
        )
        self.assertNotIn(checkers.NATIONAL_NOT_FLAGGED, codes)

    def test_pending_list(self):
        factories.AllocationFactory.create(
            contact_email=self.user.name, status='N'
        )
        factories.AllocationFactory.create(
            contact_email=self.user.name, status='E'
        )
        factories.AllocationFactory.create(
            contact_email=self.user.name, status='A'
        )
        factories.AllocationFactory.create(
            contact_email=self.user.name, status='R'
        )
        factories.AllocationFactory.create(
            contact_email=self.user.name, status='X'
        )
        factories.AllocationFactory.create(
            contact_email=self.user.name, status='J'
        )
        factories.AllocationFactory.create(
            contact_email=self.user.name, status='D'
        )
        url = reverse('horizon:allocation:requests:allocation_requests')
        response = self.client.get(url)
        self.assertStatusCode(response, 200)
        self.assertEqual(len(response.context['allocation_list'].data), 3)
        for allocation in response.context['allocation_list'].data:
            self.assertIn(allocation.status, ['N', 'E', 'X'])

    def test_allocation_view(self):
        allocation = factories.AllocationFactory.create(
            contact_email=self.user.name
        )
        url = reverse(
            'horizon:allocation:requests:allocation_view',
            args=(allocation.id,),
        )
        response = self.client.get(url)
        self.assertStatusCode(response, 200)

    def test_allocation_view_current_resources_shows_approved_bundle(self):
        """Regression test for NECTAR-15383.

        When viewing a pending amendment, the "Current Resources" column
        must show the previously-approved bundle, not the newly-requested
        one.  Before the fix the Bundle row rendered ``allocation.bundle``
        (the requested bundle) instead of ``approved_allocation.bundle``.
        """
        gold = models.Bundle.objects.get(name='gold')
        silver = models.Bundle.objects.get(name='silver')

        # The live record the operator is viewing: a pending update that
        # now requests the 'gold' bundle (cf. "Extreme" in the ticket).
        pending = factories.AllocationFactory.create(
            contact_email=self.user.name,
            status=models.AllocationRequest.UPDATE_PENDING,
            bundle=gold,
            modified_time='2026-05-20 02:52:00+00:00',
        )
        # The previously-approved revision (a history record), with the
        # 'silver' bundle (cf. "Powerful" in the ticket).
        factories.AllocationFactory.create(
            contact_email=self.user.name,
            status=models.AllocationRequest.APPROVED,
            bundle=silver,
            parent_request=pending,
            modified_time='2026-05-13 04:40:00+00:00',
        )

        url = reverse(
            'horizon:allocation:requests:allocation_view',
            args=(pending.id,),
        )
        response = self.client.get(url)
        self.assertStatusCode(response, 200)

        # The view should resolve the previously-approved revision as the
        # "current" allocation, and its bundle is what must be displayed.
        approved_allocation = response.context['approved_allocation']
        self.assertEqual(approved_allocation.bundle, silver)
        self.assertContains(response, 'Current Resources')
        self.assertContains(response, silver.name)

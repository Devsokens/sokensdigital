from datetime import date, timedelta

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import Q, Sum
from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_view
from core.pagination import SelectorPagination
from rest_framework import mixins, permissions, status, viewsets
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from core.firestore_client import set_chat_room_members, upsert_chat_room
from core.notifications import notify_roles
from core.permissions import has_role
from core.storage import upload_project_document, upload_task_comment_attachment
from core.constants import ROLE_SUPER_ADMIN, ROLE_PROJECT_MANAGER, ROLE_COMPTABLE, ROLE_RESPONSABLE_OPERATIONS, ROLE_RESPONSABLE_TECHNIQUE
from projects.notifications import (
    notify_project_lead_assigned, notify_project_member_added, notify_task_assigned, notify_task_comment,
)
from projects.models import (
    Project, ProjectDocument, ProjectMember, ProjectTask, ProjectTaskComment, ProjectSubtask, Timesheet,
)
from projects.serializers import (
    ProjectDocumentSerializer, ProjectMemberSerializer, ProjectSerializer, ProjectTaskCommentSerializer,
    ProjectTaskSerializer, ProjectUserBriefSerializer, TimesheetSerializer,
    EpicSerializer, LabelSerializer, SprintSerializer, ProjectSubtaskSerializer,
)

MANAGER_ROLES = (ROLE_PROJECT_MANAGER,)
WIDE_READ_ROLES = (ROLE_COMPTABLE, ROLE_RESPONSABLE_OPERATIONS, ROLE_RESPONSABLE_TECHNIQUE)


class IsProjectManagerOrReadOnly(permissions.BasePermission):
    """Any team member can read a project; only its lead (or a
    Super-Admin/Chef de Projet) can create/edit it."""

    def has_permission(self, request, view):
        if request.method == 'POST':
            return has_role(request.user, *MANAGER_ROLES, ROLE_SUPER_ADMIN)
        return request.user and request.user.is_authenticated

    def has_object_permission(self, request, view, obj):
        if request.method in permissions.SAFE_METHODS:
            return (
                obj.lead_project_manager_id == request.user.id
                or obj.memberships.filter(user=request.user).exists()
                or has_role(request.user, *WIDE_READ_ROLES, ROLE_SUPER_ADMIN)
            )
        return obj.lead_project_manager_id == request.user.id or has_role(request.user, ROLE_SUPER_ADMIN)


@extend_schema_view(
    list=extend_schema(tags=['Technique & Projets'], summary='List projects', description='Projects the user leads, is a member of, or all of them for wide-read roles.'),
    create=extend_schema(tags=['Technique & Projets'], summary='Create a project', description='Restricted to Chef de Projet and Super-Admin.'),
    retrieve=extend_schema(tags=['Technique & Projets'], summary='Get a project'),
    update=extend_schema(tags=['Technique & Projets'], summary='Update a project'),
    partial_update=extend_schema(tags=['Technique & Projets'], summary='Partially update a project'),
    destroy=extend_schema(tags=['Technique & Projets'], summary='Delete a project'),
)
class ProjectViewSet(viewsets.ModelViewSet):
    serializer_class = ProjectSerializer
    permission_classes = [IsProjectManagerOrReadOnly]
    # `?page_size=` : les listes de choix (rattacher un besoin à un projet)
    # doivent voir tous les projets, pas seulement les 25 plus récents —
    # un projet lancé depuis longtemps peut encore avoir des besoins.
    pagination_class = SelectorPagination

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return Project.objects.none()
        user = self.request.user
        qs = Project.objects.select_related('lead_project_manager', 'client').prefetch_related(
            'memberships__user', 'pinned_by', 'tasks',
        )
        if has_role(user, *WIDE_READ_ROLES, ROLE_SUPER_ADMIN):
            qs = qs
        else:
            qs = qs.filter(Q(lead_project_manager=user) | Q(memberships__user=user)).distinct()

        search = self.request.query_params.get('search')
        if search:
            qs = qs.filter(name__icontains=search)
        client_id = self.request.query_params.get('client')
        if client_id:
            qs = qs.filter(client_id=client_id)
        return qs

    def perform_create(self, serializer):
        lead = serializer.validated_data.get('lead_project_manager') or self.request.user
        project = serializer.save(lead_project_manager=lead)
        upsert_chat_room(f'project-{project.id}', {
            'name': f'Salon {project.name}',
            'roomType': 'PROJECT',
            'projectId': str(project.id),
        })
        self._sync_chat_room_members(project)
        notify_roles(
            (*MANAGER_ROLES, ROLE_SUPER_ADMIN),
            title='Nouveau projet créé',
            message=f'Projet « {project.name} » créé.',
            notification_type='GENERAL',
            link='/admin/technique/projets',
            # Le chef désigné reçoit sa propre notification juste après.
            exclude=[self.request.user, lead],
        )
        # Chef de projet : in-app + push + e-mail. Les membres d'équipe sont
        # prévenus un par un à leur ajout (add_member), le formulaire de
        # création les ajoutant chacun dans un appel séparé.
        notify_project_lead_assigned(project, to_user=lead, actor=self.request.user)

    def perform_update(self, serializer):
        previous_lead_id = serializer.instance.lead_project_manager_id
        project = serializer.save()
        if project.lead_project_manager_id and project.lead_project_manager_id != previous_lead_id:
            notify_project_lead_assigned(project, to_user=project.lead_project_manager, actor=self.request.user)

    def perform_destroy(self, instance):
        name = instance.name
        super().perform_destroy(instance)
        notify_roles(
            (*MANAGER_ROLES, ROLE_SUPER_ADMIN),
            title='Projet supprimé',
            message=f'Projet « {name} » supprimé.',
            notification_type='GENERAL',
            link='/admin/technique/projets',
            exclude=self.request.user,
        )

    def _sync_chat_room_members(self, project):
        """Pushes the current lead + team member firebase_uids to the
        project's chat room — firestore.rules' PROJECT-room read check is
        `request.auth.uid in resource.data.memberUids`, and only the Admin
        SDK (here) can write chatRooms directly. Members without a
        firebase_uid yet (never logged in) are silently skipped — they'll
        be added next time this runs after their first login links it."""
        uids = set()
        if project.lead_project_manager_id and project.lead_project_manager.firebase_uid:
            uids.add(project.lead_project_manager.firebase_uid)
        for member in project.memberships.select_related('user').all():
            if member.user.firebase_uid:
                uids.add(member.user.firebase_uid)
        set_chat_room_members(f'project-{project.id}', list(uids))

    @extend_schema(
        tags=['Technique & Projets'],
        summary='Add a member to the project',
        request=ProjectMemberSerializer,
        responses={201: ProjectMemberSerializer},
    )
    @action(detail=True, methods=['post'], url_path='members')
    def add_member(self, request, pk=None):
        project = self.get_object()
        if not (project.lead_project_manager_id == request.user.id or has_role(request.user, ROLE_SUPER_ADMIN)):
            return Response(status=status.HTTP_403_FORBIDDEN)
        serializer = ProjectMemberSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        membership = serializer.save(project=project)
        self._sync_chat_room_members(project)
        notify_project_member_added(project, to_user=membership.user, actor=request.user)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    @extend_schema(tags=['Technique & Projets'], summary='Remove a member from the project')
    @action(detail=True, methods=['delete'], url_path=r'members/(?P<membership_id>[^/.]+)')
    def remove_member(self, request, pk=None, membership_id=None):
        project = self.get_object()
        if not (project.lead_project_manager_id == request.user.id or has_role(request.user, ROLE_SUPER_ADMIN)):
            return Response(status=status.HTTP_403_FORBIDDEN)
        membership = ProjectMember.objects.filter(id=membership_id, project=project).first()
        if not membership:
            return Response(status=status.HTTP_404_NOT_FOUND)
        # Instance .delete(), not queryset .delete() — LoggedModel writes an
        # AuditLog entry on the former, bulk deletes skip it entirely.
        membership.delete(user=request.user)
        self._sync_chat_room_members(project)
        return Response(status=status.HTTP_204_NO_CONTENT)

    def _is_lead_or_admin(self, request, project):
        return project.lead_project_manager_id == request.user.id or has_role(request.user, ROLE_SUPER_ADMIN)

    def _is_project_member(self, request, project):
        return (
            self._is_lead_or_admin(request, project)
            or project.memberships.filter(user=request.user).exists()
        )

    @extend_schema(
        tags=['Technique & Projets'],
        summary='List / submit timesheets for this project',
        description='Team members see and submit only their own entries; the project lead sees everyone\'s.',
        request=TimesheetSerializer,
        responses={200: TimesheetSerializer(many=True), 201: TimesheetSerializer},
    )
    @action(detail=True, methods=['get', 'post'], url_path='timesheets', permission_classes=[permissions.IsAuthenticated])
    def timesheets(self, request, pk=None):
        project = self.get_object()
        if not self._is_project_member(request, project):
            return Response(status=status.HTTP_403_FORBIDDEN)

        if request.method == 'POST':
            serializer = TimesheetSerializer(data=request.data, context={'project': project})
            serializer.is_valid(raise_exception=True)
            if Timesheet.objects.filter(
                project=project, user=request.user,
                date=serializer.validated_data['date'], task=serializer.validated_data.get('task'),
            ).exists():
                return Response(
                    {'detail': 'Une feuille de temps existe déjà pour cette date sur cette tâche.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            serializer.save(project=project, user=request.user)
            return Response(serializer.data, status=status.HTTP_201_CREATED)

        qs = Timesheet.objects.filter(project=project).select_related('user', 'task')
        if not self._is_lead_or_admin(request, project):
            qs = qs.filter(user=request.user)
        return Response(TimesheetSerializer(qs, many=True).data)

    @extend_schema(
        tags=['Technique & Projets'],
        summary='Validate or reject a timesheet entry',
        request={'application/json': {'type': 'object', 'properties': {'status': {'type': 'string', 'enum': ['VALIDE', 'REJETE']}}}},
        responses={200: TimesheetSerializer},
    )
    @action(
        detail=True, methods=['post'], url_path=r'timesheets/(?P<timesheet_id>[^/.]+)/validate',
        permission_classes=[permissions.IsAuthenticated],
    )
    def validate_timesheet(self, request, pk=None, timesheet_id=None):
        project = self.get_object()
        if not self._is_lead_or_admin(request, project):
            return Response(status=status.HTTP_403_FORBIDDEN)
        new_status = request.data.get('status')
        if new_status not in (Timesheet.Status.VALIDE, Timesheet.Status.REJETE):
            return Response(
                {'detail': 'status doit être VALIDE ou REJETE.'}, status=status.HTTP_400_BAD_REQUEST,
            )
        timesheet = Timesheet.objects.filter(id=timesheet_id, project=project).first()
        if not timesheet:
            return Response(status=status.HTTP_404_NOT_FOUND)
        timesheet.status = new_status
        timesheet.save(update_fields=['status'])
        return Response(TimesheetSerializer(timesheet).data)

    @extend_schema(
        tags=['Technique & Projets'],
        summary='Toggle the requesting user\'s personal pin on a project',
        request=None,
        responses={200: {'type': 'object', 'properties': {'is_pinned': {'type': 'boolean'}}}},
    )
    @action(detail=True, methods=['post'], url_path='pin', permission_classes=[permissions.IsAuthenticated])
    def toggle_pin(self, request, pk=None):
        project = self.get_object()
        if project.pinned_by.filter(id=request.user.id).exists():
            project.pinned_by.remove(request.user)
            pinned = False
        else:
            project.pinned_by.add(request.user)
            pinned = True
        return Response({'is_pinned': pinned})

    @extend_schema(
        tags=['Technique & Projets'],
        summary='List / add checklist tasks for a project',
        description='Any project member can view and add checklist tasks.',
        request=ProjectTaskSerializer,
        responses={200: ProjectTaskSerializer(many=True), 201: ProjectTaskSerializer},
    )
    @action(detail=True, methods=['get', 'post'], url_path='tasks', permission_classes=[permissions.IsAuthenticated])
    def tasks(self, request, pk=None):
        project = self.get_object()
        if not self._is_project_member(request, project):
            return Response(status=status.HTTP_403_FORBIDDEN)

        if request.method == 'POST':
            serializer = ProjectTaskSerializer(data=request.data, context={'project': project})
            serializer.is_valid(raise_exception=True)
            task = serializer.save(project=project)
            for assignee in task.assignees.all():
                notify_task_assigned(task, to_user=assignee, actor=request.user)
            return Response(serializer.data, status=status.HTTP_201_CREATED)

        qs = project.tasks.prefetch_related('assignees', 'labels', 'subtasks')
        return Response(ProjectTaskSerializer(qs, many=True).data)

    @extend_schema(
        tags=['Technique & Projets'],
        summary='Update or delete a checklist task',
        description='Any project member can toggle/edit or delete a checklist task.',
        request=ProjectTaskSerializer,
        responses={200: ProjectTaskSerializer},
    )
    @action(
        detail=True, methods=['patch', 'delete'], url_path=r'tasks/(?P<task_id>[^/.]+)',
        permission_classes=[permissions.IsAuthenticated],
    )
    def task_detail(self, request, pk=None, task_id=None):
        project = self.get_object()
        if not self._is_project_member(request, project):
            return Response(status=status.HTTP_403_FORBIDDEN)

        task = project.tasks.filter(id=task_id).first()
        if not task:
            return Response(status=status.HTTP_404_NOT_FOUND)

        if request.method == 'DELETE':
            task.delete(user=request.user)
            return Response(status=status.HTTP_204_NO_CONTENT)

        # Assignés avant modification, pour ne notifier par e-mail que les
        # nouveaux — pas ceux qui étaient déjà sur la tâche.
        previous_assignee_ids = set(task.assignees.values_list('id', flat=True))
        serializer = ProjectTaskSerializer(task, data=request.data, partial=True, context={'project': project})
        serializer.is_valid(raise_exception=True)
        task = serializer.save()
        for assignee in task.assignees.exclude(id__in=previous_assignee_ids):
            notify_task_assigned(task, to_user=assignee, actor=request.user)
        return Response(serializer.data)

    @extend_schema(
        tags=['Technique & Projets'],
        summary='List / add comments on a checklist task',
        description='Any project member can view and post comments on a task. Pièce jointe optionnelle (multipart).',
        request=ProjectTaskCommentSerializer,
        responses={200: ProjectTaskCommentSerializer(many=True), 201: ProjectTaskCommentSerializer},
    )
    @action(
        detail=True, methods=['get', 'post'], url_path=r'tasks/(?P<task_id>[^/.]+)/comments',
        permission_classes=[permissions.IsAuthenticated],
        parser_classes=[MultiPartParser, FormParser, JSONParser],
    )
    def task_comments(self, request, pk=None, task_id=None):
        project = self.get_object()
        if not self._is_project_member(request, project):
            return Response(status=status.HTTP_403_FORBIDDEN)

        task = project.tasks.filter(id=task_id).first()
        if not task:
            return Response(status=status.HTTP_404_NOT_FOUND)

        if request.method == 'POST':
            body = request.data.get('body', '')
            uploaded = request.FILES.get('attachment')
            if not body.strip() and not uploaded:
                return Response({'detail': 'Un message ou une pièce jointe est requis.'}, status=status.HTTP_400_BAD_REQUEST)
            attachment_path = ''
            attachment_name = ''
            if uploaded:
                try:
                    attachment_path = upload_task_comment_attachment(uploaded, str(project.id))
                except DjangoValidationError as exc:
                    return Response({'detail': exc.messages[0] if exc.messages else str(exc)}, status=status.HTTP_400_BAD_REQUEST)
                attachment_name = uploaded.name
            comment = ProjectTaskComment.objects.create(
                task=task, author=request.user, body=body,
                attachment_path=attachment_path, attachment_name=attachment_name,
            )
            notify_task_comment(task, author=request.user)
            return Response(ProjectTaskCommentSerializer(comment).data, status=status.HTTP_201_CREATED)

        qs = task.comments.select_related('author')
        return Response(ProjectTaskCommentSerializer(qs, many=True).data)

    @extend_schema(
        tags=['Technique & Projets'],
        summary='List / add subtasks for a checklist task',
        request=ProjectSubtaskSerializer,
        responses={200: ProjectSubtaskSerializer(many=True), 201: ProjectSubtaskSerializer},
    )
    @action(
        detail=True, methods=['get', 'post'], url_path=r'tasks/(?P<task_id>[^/.]+)/subtasks',
        permission_classes=[permissions.IsAuthenticated],
    )
    def task_subtasks(self, request, pk=None, task_id=None):
        project = self.get_object()
        if not self._is_project_member(request, project):
            return Response(status=status.HTTP_403_FORBIDDEN)

        task = project.tasks.filter(id=task_id).first()
        if not task:
            return Response(status=status.HTTP_404_NOT_FOUND)

        if request.method == 'POST':
            serializer = ProjectSubtaskSerializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            serializer.save(task=task)
            return Response(serializer.data, status=status.HTTP_201_CREATED)

        qs = task.subtasks.all()
        return Response(ProjectSubtaskSerializer(qs, many=True).data)

    @extend_schema(
        tags=['Technique & Projets'],
        summary='Update or delete a subtask',
        request=ProjectSubtaskSerializer,
        responses={200: ProjectSubtaskSerializer},
    )
    @action(
        detail=True, methods=['patch', 'delete'], url_path=r'tasks/(?P<task_id>[^/.]+)/subtasks/(?P<subtask_id>[^/.]+)',
        permission_classes=[permissions.IsAuthenticated],
    )
    def subtask_detail(self, request, pk=None, task_id=None, subtask_id=None):
        project = self.get_object()
        if not self._is_project_member(request, project):
            return Response(status=status.HTTP_403_FORBIDDEN)

        subtask = ProjectSubtask.objects.filter(id=subtask_id, task_id=task_id, task__project=project).first()
        if not subtask:
            return Response(status=status.HTTP_404_NOT_FOUND)

        if request.method == 'DELETE':
            subtask.delete(user=request.user)
            return Response(status=status.HTTP_204_NO_CONTENT)

        serializer = ProjectSubtaskSerializer(subtask, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)

    @extend_schema(
        tags=['Technique & Projets'],
        summary='List / create epics for a project',
        request=EpicSerializer,
        responses={200: EpicSerializer(many=True), 201: EpicSerializer},
    )
    @action(detail=True, methods=['get', 'post'], url_path='epics', permission_classes=[permissions.IsAuthenticated])
    def epics(self, request, pk=None):
        project = self.get_object()
        if not self._is_project_member(request, project):
            return Response(status=status.HTTP_403_FORBIDDEN)

        if request.method == 'POST':
            serializer = EpicSerializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            serializer.save(project=project)
            return Response(serializer.data, status=status.HTTP_201_CREATED)

        return Response(EpicSerializer(project.epics.all(), many=True).data)

    @extend_schema(tags=['Technique & Projets'], summary='Update or delete an epic', request=EpicSerializer, responses={200: EpicSerializer})
    @action(
        detail=True, methods=['patch', 'delete'], url_path=r'epics/(?P<epic_id>[^/.]+)',
        permission_classes=[permissions.IsAuthenticated],
    )
    def epic_detail(self, request, pk=None, epic_id=None):
        project = self.get_object()
        if not self._is_project_member(request, project):
            return Response(status=status.HTTP_403_FORBIDDEN)
        epic = project.epics.filter(id=epic_id).first()
        if not epic:
            return Response(status=status.HTTP_404_NOT_FOUND)
        if request.method == 'DELETE':
            epic.delete(user=request.user)
            return Response(status=status.HTTP_204_NO_CONTENT)
        serializer = EpicSerializer(epic, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)

    @extend_schema(
        tags=['Technique & Projets'],
        summary='List / create labels for a project',
        request=LabelSerializer,
        responses={200: LabelSerializer(many=True), 201: LabelSerializer},
    )
    @action(detail=True, methods=['get', 'post'], url_path='labels', permission_classes=[permissions.IsAuthenticated])
    def labels(self, request, pk=None):
        project = self.get_object()
        if not self._is_project_member(request, project):
            return Response(status=status.HTTP_403_FORBIDDEN)

        if request.method == 'POST':
            serializer = LabelSerializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            # Saisie rapide : un nom déjà pris (casse ignorée) renvoie
            # l'étiquette existante au lieu d'un doublon ou d'une erreur
            # d'unicité en base.
            existing = project.labels.filter(name__iexact=serializer.validated_data['name']).first()
            if existing:
                return Response(LabelSerializer(existing).data, status=status.HTTP_200_OK)
            serializer.save(project=project)
            return Response(serializer.data, status=status.HTTP_201_CREATED)

        return Response(LabelSerializer(project.labels.all(), many=True).data)

    @extend_schema(tags=['Technique & Projets'], summary='Update or delete a label', request=LabelSerializer, responses={200: LabelSerializer})
    @action(
        detail=True, methods=['patch', 'delete'], url_path=r'labels/(?P<label_id>[^/.]+)',
        permission_classes=[permissions.IsAuthenticated],
    )
    def label_detail(self, request, pk=None, label_id=None):
        project = self.get_object()
        if not self._is_project_member(request, project):
            return Response(status=status.HTTP_403_FORBIDDEN)
        label = project.labels.filter(id=label_id).first()
        if not label:
            return Response(status=status.HTTP_404_NOT_FOUND)
        if request.method == 'DELETE':
            label.delete(user=request.user)
            return Response(status=status.HTTP_204_NO_CONTENT)
        serializer = LabelSerializer(label, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        new_name = serializer.validated_data.get('name')
        if new_name and project.labels.filter(name__iexact=new_name).exclude(id=label.id).exists():
            return Response({'name': ['Une étiquette porte déjà ce nom.']}, status=status.HTTP_400_BAD_REQUEST)
        serializer.save()
        return Response(serializer.data)

    @extend_schema(
        tags=['Technique & Projets'],
        summary='List / create sprints for a project',
        request=SprintSerializer,
        responses={200: SprintSerializer(many=True), 201: SprintSerializer},
    )
    @action(detail=True, methods=['get', 'post'], url_path='sprints', permission_classes=[permissions.IsAuthenticated])
    def sprints(self, request, pk=None):
        project = self.get_object()
        if not self._is_project_member(request, project):
            return Response(status=status.HTTP_403_FORBIDDEN)

        if request.method == 'POST':
            serializer = SprintSerializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            serializer.save(project=project)
            return Response(serializer.data, status=status.HTTP_201_CREATED)

        return Response(SprintSerializer(project.sprints.all(), many=True).data)

    @extend_schema(tags=['Technique & Projets'], summary='Update or delete a sprint', request=SprintSerializer, responses={200: SprintSerializer})
    @action(
        detail=True, methods=['patch', 'delete'], url_path=r'sprints/(?P<sprint_id>[^/.]+)',
        permission_classes=[permissions.IsAuthenticated],
    )
    def sprint_detail(self, request, pk=None, sprint_id=None):
        project = self.get_object()
        if not self._is_project_member(request, project):
            return Response(status=status.HTTP_403_FORBIDDEN)
        sprint = project.sprints.filter(id=sprint_id).first()
        if not sprint:
            return Response(status=status.HTTP_404_NOT_FOUND)
        if request.method == 'DELETE':
            sprint.delete(user=request.user)
            return Response(status=status.HTTP_204_NO_CONTENT)
        serializer = SprintSerializer(sprint, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)

    @extend_schema(
        tags=['Technique & Projets'],
        summary='Upload / list source documents',
        description='Documents sources du projet (cahier des charges, contrats...) — bucket privé, URL signée à la lecture.',
        request={'multipart/form-data': {'type': 'object', 'properties': {'file': {'type': 'string', 'format': 'binary'}}}},
        responses={200: ProjectDocumentSerializer(many=True), 201: ProjectDocumentSerializer},
    )
    @action(detail=True, methods=['get', 'post'], url_path='documents', permission_classes=[permissions.IsAuthenticated])
    def documents(self, request, pk=None):
        project = self.get_object()
        if not self._is_project_member(request, project):
            return Response(status=status.HTTP_403_FORBIDDEN)

        if request.method == 'POST':
            uploaded = request.FILES.get('file')
            if not uploaded:
                return Response({'detail': 'Fichier manquant.'}, status=status.HTTP_400_BAD_REQUEST)
            try:
                storage_path = upload_project_document(uploaded, str(project.id))
            except DjangoValidationError as exc:
                return Response({'detail': exc.messages[0] if exc.messages else str(exc)}, status=status.HTTP_400_BAD_REQUEST)
            document = ProjectDocument.objects.create(
                project=project, storage_path=storage_path,
                original_filename=uploaded.name, uploaded_by=request.user,
            )
            return Response(ProjectDocumentSerializer(document).data, status=status.HTTP_201_CREATED)

        return Response(ProjectDocumentSerializer(project.documents.select_related('uploaded_by'), many=True).data)

    @action(
        detail=True, methods=['delete'], url_path=r'documents/(?P<document_id>[^/.]+)',
        permission_classes=[permissions.IsAuthenticated],
    )
    def delete_document(self, request, pk=None, document_id=None):
        """Retirer un document : son auteur, le chef de projet ou le Super-Admin."""
        project = self.get_object()
        try:
            document = project.documents.filter(pk=document_id).first()
        except (DjangoValidationError, ValueError):
            document = None
        if document is None:
            return Response(status=status.HTTP_404_NOT_FOUND)
        if not (document.uploaded_by_id == request.user.id or self._is_lead_or_admin(request, project)):
            return Response({'detail': "Seul l'auteur du document ou le chef de projet peut le retirer."}, status=status.HTTP_403_FORBIDDEN)
        document.delete(user=request.user)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(
        tags=['Technique & Projets'],
        summary='Per-member productivity stats',
        description=(
            'Pour chaque membre de l\'équipe : tâches assignées/terminées et heures loguées '
            '(Timesheet) — alimente l\'onglet Statistiques du détail projet.'
        ),
    )
    @action(detail=True, methods=['get'], url_path='stats', permission_classes=[permissions.IsAuthenticated])
    def stats(self, request, pk=None):
        project = self.get_object()
        if not self._is_project_member(request, project):
            return Response(status=status.HTTP_403_FORBIDDEN)

        tasks = list(project.tasks.prefetch_related('assignees').all())
        hours_qs = project.timesheets.values('user_id').annotate(total_hours=Sum('hours'))
        hours_by_user = {row['user_id']: float(row['total_hours'] or 0) for row in hours_qs}

        members = [project.lead_project_manager] if project.lead_project_manager else []
        members += [m.user for m in project.memberships.select_related('user').all()]
        seen_ids = set()
        rows = []
        for user in members:
            if not user or user.id in seen_ids:
                continue
            seen_ids.add(user.id)
            assigned = [t for t in tasks if any(a.id == user.id for a in t.assignees.all())]
            done = [t for t in assigned if t.status == ProjectTask.Status.TERMINE]
            rows.append({
                'user': ProjectUserBriefSerializer(user).data,
                'tasks_assigned': len(assigned),
                'tasks_done': len(done),
                'hours_logged': hours_by_user.get(user.id, 0),
            })
        return Response({'members': rows})


def _visible_projects_for(user):
    """Projects a user can see team-wide timesheet data for: everything
    they lead, or every project for wide-read / Super-Admin roles."""
    if has_role(user, *WIDE_READ_ROLES, ROLE_SUPER_ADMIN):
        return Project.objects.all()
    return Project.objects.filter(lead_project_manager=user)


def _week_start(value):
    """Monday of the week containing `value` (an ISO date string), or of
    the current week if `value` is missing/invalid."""
    if value:
        try:
            d = date.fromisoformat(value)
        except ValueError:
            d = timezone.now().date()
    else:
        d = timezone.now().date()
    return d - timedelta(days=d.weekday())


@extend_schema(
    tags=['Technique & Projets'],
    summary='Weekly team timesheet grid',
    description=(
        'Per-member, per-task, per-day hours for one week, across every project the '
        'requester leads (or every project for wide-read roles). Read-only overview '
        'used by the Team Timesheet screen.'
    ),
    parameters=[OpenApiParameter('week_start', str, description='Monday of the target week (YYYY-MM-DD). Defaults to the current week.')],
)
class TeamTimesheetView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        projects = _visible_projects_for(request.user)
        week_start = _week_start(request.query_params.get('week_start'))
        days = [week_start + timedelta(days=i) for i in range(7)]

        entries = (
            Timesheet.objects.filter(project__in=projects, date__range=(days[0], days[-1]))
            .select_related('user', 'task', 'project')
            .order_by('user__first_name', 'user__last_name', 'date')
        )

        members = {}
        day_status_counts = {}
        for entry in entries:
            u = entry.user
            member = members.setdefault(u.id, {
                'user': ProjectUserBriefSerializer(u).data,
                'daily_totals': {d.isoformat(): 0 for d in days},
                'tasks': {},
            })
            key = (entry.project_id, entry.task_id)
            task_row = member['tasks'].setdefault(key, {
                'project_name': entry.project.name,
                'task_title': entry.task.title if entry.task else None,
                'daily_hours': {d.isoformat(): 0 for d in days},
                'total': 0,
            })
            iso = entry.date.isoformat()
            task_row['daily_hours'][iso] += entry.hours
            task_row['total'] += entry.hours
            member['daily_totals'][iso] += entry.hours

            counts = day_status_counts.setdefault(u.id, {}).setdefault(iso, {'SOUMIS': 0, 'VALIDE': 0, 'REJETE': 0})
            counts[entry.status] += 1

        results = []
        for user_id, member in members.items():
            daily_status = {}
            week_has_rejected = week_has_pending = week_has_entries = False
            for d in days:
                iso = d.isoformat()
                counts = day_status_counts.get(user_id, {}).get(iso)
                if not counts or sum(counts.values()) == 0:
                    daily_status[iso] = None
                    continue
                week_has_entries = True
                if counts['REJETE'] > 0:
                    daily_status[iso] = 'REJETE'
                    week_has_rejected = True
                elif counts['SOUMIS'] > 0:
                    daily_status[iso] = 'SOUMIS'
                    week_has_pending = True
                else:
                    daily_status[iso] = 'VALIDE'

            if week_has_rejected:
                week_status = 'REJECTED'
            elif week_has_pending:
                week_status = 'PARTIAL'
            elif week_has_entries:
                week_status = 'APPROVED'
            else:
                week_status = 'PARTIAL'

            results.append({
                'user': member['user'],
                'week_status': week_status,
                'daily_totals': member['daily_totals'],
                'daily_status': daily_status,
                'week_total': sum(member['daily_totals'].values()),
                'tasks': list(member['tasks'].values()),
            })

        return Response({
            'week_start': days[0].isoformat(),
            'days': [d.isoformat() for d in days],
            'members': results,
        })


@extend_schema(
    tags=['Technique & Projets'],
    summary="Approve or reject a member's submitted hours for one day",
    description=(
        'Bulk-updates every SOUMIS entry for that user/date, across projects the '
        'requester can see, in one call — mirrors approving a whole day in the grid.'
    ),
    request={'application/json': {'type': 'object', 'properties': {
        'user_id': {'type': 'string'}, 'date': {'type': 'string', 'format': 'date'},
        'status': {'type': 'string', 'enum': ['VALIDE', 'REJETE']},
    }}},
    responses={200: {'type': 'object', 'properties': {'updated': {'type': 'integer'}}}},
)
class TeamTimesheetDayActionView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        user_id = request.data.get('user_id')
        date_str = request.data.get('date')
        new_status = request.data.get('status')
        if not user_id or not date_str:
            return Response({'detail': 'user_id et date sont requis.'}, status=status.HTTP_400_BAD_REQUEST)
        if new_status not in (Timesheet.Status.VALIDE, Timesheet.Status.REJETE):
            return Response({'detail': 'status doit être VALIDE ou REJETE.'}, status=status.HTTP_400_BAD_REQUEST)

        projects = _visible_projects_for(request.user)
        updated = Timesheet.objects.filter(
            project__in=projects, user_id=user_id, date=date_str, status=Timesheet.Status.SOUMIS,
        ).update(status=new_status)
        if updated == 0:
            return Response(status=status.HTTP_404_NOT_FOUND)
        return Response({'updated': updated})

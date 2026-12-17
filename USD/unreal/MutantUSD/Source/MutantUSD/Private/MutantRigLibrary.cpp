#include "MutantRigLibrary.h"

#include "Animation/MorphTarget.h"
#include "Animation/Skeleton.h"
#include "ControlRigGizmoLibrary.h"
#include "Engine/SkeletalMesh.h"
#include "Engine/StaticMesh.h"
#include "Materials/Material.h"
#include "MeshDescription.h"
#include "StaticMeshAttributes.h"
#include "UObject/Package.h"

void UMutantRigLibrary::StartShapeLibrary(UControlRigShapeLibrary* Library, const UControlRigShapeLibrary* Source)
{
	if (Library && Source)
	{
		Library->DefaultShape = Source->DefaultShape;
		Library->DefaultMaterial = Source->DefaultMaterial;
		Library->XRayMaterial = Source->XRayMaterial;
		Library->MaterialColorParameter = Source->MaterialColorParameter;
		Library->MaterialHoveredParameter = Source->MaterialHoveredParameter;
		Library->MaterialHoveredColorParameter = Source->MaterialHoveredColorParameter;
		Library->Shapes.Reset();
		// the meshes of an earlier import would stay in the file for ever
		TArray<UObject*> Old;
		GetObjectsWithOuter(Library, Old, false);
		for (UObject* Object : Old)
		{
			if (Object->IsA<UStaticMesh>())
			{
				Object->ClearFlags(RF_Public | RF_Standalone);
				Object->Rename(nullptr, GetTransientPackage(), REN_DontCreateRedirectors | REN_NonTransactional);
			}
		}
		Library->MarkPackageDirty();
	}
}

TArray<FName> UMutantRigLibrary::AddMorphCurves(USkeletalMesh* Mesh)
{
	TArray<FName> Names;
	if (Mesh && Mesh->GetSkeleton())
	{
		for (const UMorphTarget* Morph : Mesh->GetMorphTargets())
		{
			Names.Add(Morph->GetFName());
			Mesh->GetSkeleton()->AccumulateCurveMetaData(Morph->GetFName(), false, true);
		}
		Mesh->GetSkeleton()->MarkPackageDirty();
	}
	return Names;
}

bool UMutantRigLibrary::AddLineShape(UControlRigShapeLibrary* Library, FName Name, const TArray<FVector>& Points,
									 const TArray<int32>& Edges, float Thickness)
{
#if WITH_EDITOR
	if (!Library || Edges.Num() < 2)
	{
		return false;
	}
	FMeshDescription Mesh;
	FStaticMeshAttributes Attributes(Mesh);
	Attributes.Register();
	TVertexAttributesRef<FVector3f> Positions = Attributes.GetVertexPositions();
	const FPolygonGroupID Group = Mesh.CreatePolygonGroup();
	Attributes.GetPolygonGroupMaterialSlotNames()[Group] = TEXT("Shape");

	const auto AddFace = [&](std::initializer_list<FVertexID> Corners)
	{
		TArray<FVertexInstanceID> Face;
		for (const FVertexID Corner : Corners)
		{
			Face.Add(Mesh.CreateVertexInstance(Corner));
		}
		Mesh.CreatePolygon(Group, Face);
	};
	TMap<int32, int32> Uses;
	for (const int32 Point : Edges)
	{
		++Uses.FindOrAdd(Point);
	}
	for (int32 Index = 0; Index + 1 < Edges.Num(); Index += 2)
	{
		if (!Points.IsValidIndex(Edges[Index]) || !Points.IsValidIndex(Edges[Index + 1]))
		{
			return false;
		}
		const FVector A = Points[Edges[Index]], B = Points[Edges[Index + 1]], Along = (B - A).GetSafeNormal();
		if (Along.IsNearlyZero())
		{
			continue;
		}
		FVector Side, Up;
		Along.FindBestAxisVectors(Side, Up);
		// a triangular tube, a little longer than the line where another one follows so that corners close
		FVertexID Ring[2][3];
		for (int32 End = 0; End < 2; ++End)
		{
			const double Longer = Uses[Edges[Index + End]] > 1 ? Thickness * 0.5 : 0.0;
			const FVector Center = End ? B + Along * Longer : A - Along * Longer;
			for (int32 Corner = 0; Corner < 3; ++Corner)
			{
				const double Angle = Corner * 2.0 * PI / 3.0;
				Ring[End][Corner] = Mesh.CreateVertex();
				Positions[Ring[End][Corner]] = FVector3f(Center + (Side * FMath::Cos(Angle) + Up * FMath::Sin(Angle)) * Thickness);
			}
		}
		for (int32 Corner = 0; Corner < 3; ++Corner)
		{
			const int32 Next = (Corner + 1) % 3;
			AddFace({Ring[0][Corner], Ring[0][Next], Ring[1][Next], Ring[1][Corner]});
			AddFace({Ring[1][Corner], Ring[1][Next], Ring[0][Next], Ring[0][Corner]});		// seen from both sides in mirrored spaces
		}
	}
	// The library only has soft references to its meshes: without RF_Standalone they are not saved with it.
	UStaticMesh* Shape = NewObject<UStaticMesh>(Library, *(TEXT("Shape_") + Name.ToString()),
												RF_Public | RF_Standalone | RF_Transactional);
	Shape->GetStaticMaterials().Add(FStaticMaterial(Library->DefaultMaterial.LoadSynchronous(), TEXT("Shape"), TEXT("Shape")));
	FStaticMeshSourceModel& Model = Shape->AddSourceModel();
	Model.BuildSettings.bRecomputeNormals = true;
	Model.BuildSettings.bRecomputeTangents = false;
	Model.BuildSettings.bGenerateLightmapUVs = false;
	Model.BuildSettings.bRemoveDegenerates = true;
	Shape->CreateMeshDescription(0, MoveTemp(Mesh));
	Shape->CommitMeshDescription(0);
	Shape->Build(true);

	FControlRigShapeDefinition Definition;
	Definition.ShapeName = Name;
	Definition.ShapeProxy = Shape;
	Definition.Library = Library;
	Library->Shapes.Add(Definition);
	Library->MarkPackageDirty();
	return true;
#else
	return false;
#endif
}

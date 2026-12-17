#pragma once

#include "CoreMinimal.h"
#include "MutantRigAsset.h"
#include "Units/RigUnit.h"
#include "RigUnit_MutantSolve.generated.h"

/** The rig bound to one hierarchy. Rebuilt whenever either of them changes. */
USTRUCT()
struct MUTANTUSD_API FRigUnit_MutantSolve_WorkData
{
	GENERATED_BODY()

	TSharedPtr<struct FMutantRigBinding> Binding;
};

/**
 * Runs a rig exported from Mutant Tools: reads the controls and their channels,
 * places the space every control lives in, and then the bones.
 */
USTRUCT(meta = (DisplayName = "Mutant Solve", Category = "Mutant", Keywords = "Maya,USD,Rig", NodeColor = "0.1, 0.5, 0.3"))
struct MUTANTUSD_API FRigUnit_MutantSolve : public FRigUnitMutable
{
	GENERATED_BODY()

	RIGVM_METHOD()
	virtual void Execute() override;

	/** The compiled rig */
	UPROPERTY(meta = (Input))
	TObjectPtr<UMutantRigAsset> Rig;

	UPROPERTY(transient)
	FRigUnit_MutantSolve_WorkData WorkData;
};

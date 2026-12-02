// A reply's product groups: match groups first, then related groups under their own heading.
import { useId } from 'react';
import type { ProductGroup } from '../api/client.ts';
import { ProductGroupView } from './ProductGroupView.tsx';

export const RELATED_HEADING = 'Other options you might consider';

interface Props {
  groups: ProductGroup[];
  /** Part of every group's `key`: a new value remounts the groups, back to the carousel. */
  groupResetKey: number;
}

/**
 * The groups of one reply: the match groups first, then the related groups (options outside
 * the request) under one "Other options you might consider" heading, each with its own label.
 * Both kinds render the same way (carousel, "View all", "No matches found").
 */
export function ReplyGroups({ groups, groupResetKey }: Props) {
  const relatedHeadingId = useId();
  // The index in the reply keeps each group's key stable whatever its kind.
  const indexed = groups.map((group, index) => ({ group, key: `${groupResetKey}-${index}-${group.label}` }));
  const matches = indexed.filter(({ group }) => group.kind !== 'related');
  const related = indexed.filter(({ group }) => group.kind === 'related');

  return (
    <>
      {matches.map(({ group, key }) => (
        <ProductGroupView key={key} group={group} />
      ))}
      {related.length > 0 && (
        <section data-testid="related-groups" aria-labelledby={relatedHeadingId} className="mt-5">
          <h3 id={relatedHeadingId} className="text-sm font-semibold text-slate-900">
            {RELATED_HEADING}
          </h3>
          {related.map(({ group, key }) => (
            <ProductGroupView key={key} group={group} headingLevel={4} />
          ))}
        </section>
      )}
    </>
  );
}
